#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Task 2+3：地形、4000 株布局、GLB/SDF/SQLite、事件与复现回归。

运行（cwd=源码）::

    D:\\SoftWare\\Anaconda\\anaconda\\python.exe -m unittest tests.test_scene -v

所有输出均位于 tempfile.TemporaryDirectory；端到端用真实 CLI 子进程执行。
合成数据只验证软件结构与算法，不代表真实 DEM、真实果园或精度证据。
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import math
import random
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image

from scene import build_orchard as bo
from scene import db as scene_db
from scene import glb_writer
from scene import orchard_layout as layout
from scene import sdf_writer
from scene import terrain_grid as tg

SOURCE_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = SOURCE_ROOT.parent
GEN_EVENTS_PATH = SOURCE_ROOT / "events" / "gen_events.py"
PYTHON = sys.executable


def _event(event_id: str, plot_id: str = "P01", tree_id=None) -> dict:
    return {
        "event_id": event_id,
        "plot_id": plot_id,
        "tree_id": tree_id,
        "x": 3.0,
        "y": 4.0,
        "z": 1420.0,
        "category": "PEST",
        "severity": 3,
        "truth_label": "REAL",
        "evidence_img": "evidence/test.jpg",
        "trigger_radius_m": 25.0,
        "trigger_window": "0-3600",
        "disposal": "SUSPECTED",
        "action": "RECHECK",
        "status": "PENDING",
    }


def _write_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


class TerrainGridTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_known_plane_bilinear_and_bounds(self):
        width, height = 40.0, 30.0
        xs = np.linspace(0.0, width, 5)
        ys = np.linspace(0.0, height, 4)
        elevation = 1420.0 + 0.25 * xs[None, :] + 0.4 * ys[:, None]
        grid = tg.TerrainGrid(elevation, width, height, data_origin=tg.SYNTHETIC_TEST)

        for x, y in ((10.0, 7.0), (2.3, 27.1), (40.0, 30.0), (0.0, 0.0)):
            expected = 1420.0 + 0.25 * x + 0.4 * y
            self.assertAlmostEqual(grid.sample(x, y), expected, places=9)
        values = grid.sample(np.array([10.0, 20.0]), np.array([7.0, 15.0]))
        np.testing.assert_allclose(values, [1425.3, 1431.0], atol=1e-9)

        for x, y in ((-1e-6, 2.0), (40.0001, 2.0), (2.0, -0.1), (2.0, 30.1)):
            with self.assertRaises(tg.TerrainOutOfBounds):
                grid.sample(x, y)

    def test_synthetic_slope_npz_hash_and_real_dem_compat(self):
        grid = tg.synthetic_slope(40.0, 30.0, base=1420.0, slope_deg=12.0, shape=(7, 5))
        self.assertEqual(grid.data_origin, tg.SYNTHETIC_TEST)
        self.assertFalse(grid.origin_known)
        for x, y in ((20.0, 15.0), (38.0, 2.0)):
            self.assertAlmostEqual(
                grid.sample(x, y),
                1420.0 + math.tan(math.radians(12.0)) * y,
                places=9,
            )
        resampled = tg.resample_to_heightmap(grid, 33)
        self.assertEqual(resampled.shape, (33, 33))
        with self.assertRaises(tg.TerrainError):
            tg.resample(grid, 32)

        path = self.root / "terrain.npz"
        digest = grid.save_npz(path)
        self.assertEqual(digest, tg.sha256_file(path))
        loaded = tg.TerrainGrid.load_npz(path, expected_sha256=digest)
        self.assertEqual(loaded.data_origin, tg.SYNTHETIC_TEST)
        self.assertEqual(loaded.origin_status, "SYNTHETIC_LOCAL_ONLY")
        self.assertAlmostEqual(loaded.sample(10.0, 20.0), grid.sample(10.0, 20.0))
        with self.assertRaises(tg.TerrainError):
            tg.TerrainGrid.load_npz(path, expected_sha256="0" * 64)

        # 兼容 dem/build_terrain.py 的 np.savez_compressed 字段；缺省 row0/col0
        # 按已约定的 SOUTH/WEST 处理，真实来源的 origin_known 不丢失。
        real_path = self.root / "real_dem.npz"
        np.savez_compressed(
            real_path,
            elevation=np.full((4, 5), 1500.0),
            width_m=40.0,
            height_m=30.0,
            origin_e=470000.0,
            origin_n=2930000.0,
            origin_known=1,
            data_origin="REAL_DEM",
        )
        real = tg.TerrainGrid.load_npz(real_path)
        self.assertEqual(real.data_origin, tg.REAL_DEM)
        self.assertTrue(real.origin_known)
        self.assertEqual(real.origin_status, "KNOWN")
        self.assertEqual((real.origin_e, real.origin_n), (470000.0, 2930000.0))

    def test_asc_two_by_two_with_and_without_nodata_header(self):
        common = (
            "ncols 2\n"
            "nrows 2\n"
            "xllcorner 100\n"
            "yllcorner 200\n"
            "cellsize 10\n"
        )
        expected_south_first = np.array([[30.0, 40.0], [10.0, 20.0]])
        variants = {
            "without_nodata": common + "10 20\n30 40\n",
            "with_nodata_after_cellsize": common + "NODATA_value -9999\n10 20\n30 40\n",
        }
        for name, text in variants.items():
            with self.subTest(name=name):
                path = self.root / f"{name}.asc"
                path.write_text(text, encoding="utf-8")
                grid = tg.load_asc(path)
                self.assertEqual(grid.shape, (2, 2))
                np.testing.assert_allclose(grid.elevation, expected_south_first)
                self.assertEqual((grid.width_m, grid.height_m), (10.0, 10.0))
                self.assertEqual((grid.origin_e, grid.origin_n), (100.0, 200.0))
                self.assertEqual(grid.sample(0.0, 0.0), 30.0)
                self.assertEqual(grid.sample(10.0, 10.0), 20.0)


class OrchardLayoutTests(unittest.TestCase):
    def test_4000_ids_blocks_spacing_and_gen_events_match(self):
        width, height = 235.0, 280.0
        rows, cols = layout.grid_shape(width, height, 3.0, 4.0)
        self.assertEqual((rows, cols), (93, 58))
        self.assertEqual(rows * cols, 5394)
        trees = layout.generate_trees(width, height, 3.0, 4.0, 4000, seed=20261204)
        self.assertEqual(len(trees), 4000)
        ids = [tree.tree_id for tree in trees]
        self.assertEqual(len(set(ids)), 4000)
        self.assertEqual(len({(tree.row_no, tree.col_no) for tree in trees}), 4000)

        for tree in trees:
            self.assertEqual(tree.tree_id, f"R{tree.row_no:02d}-T{tree.col_no:02d}")
            self.assertAlmostEqual(tree.x, (tree.col_no - 1) * 4.0 + 2.0, places=6)
            self.assertAlmostEqual(tree.y, (tree.row_no - 1) * 3.0 + 1.5, places=6)
            self.assertEqual(tree.block_id, layout.block_id_for(tree.row_no, tree.col_no))
            self.assertTrue(3.0 <= tree.height_m <= 4.0)
            self.assertTrue(2.5 <= tree.crown_diam_m <= 4.0)
            self.assertTrue(0.0 <= tree.canopy_density <= 1.0)
            self.assertIn(tree.health_class, (0, 1, 2, 3))
        self.assertEqual(layout.block_id_for(8, 8), "B00-00")
        self.assertEqual(layout.block_id_for(9, 9), "B01-01")
        self.assertEqual(layout.block_id_for(16, 16), "B01-01")
        self.assertEqual(layout.block_id_for(17, 17), "B02-02")

        spec = importlib.util.spec_from_file_location("gen_events_for_scene_test", GEN_EVENTS_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        expected = module.build_trees(width, height, 3.0, 4.0, 4000, random.Random(123))
        actual = layout.build_trees(width, height, 3.0, 4.0, 4000, random.Random(456))
        self.assertEqual(set(actual), set(expected))
        self.assertEqual(
            {key: value[0] for key, value in actual.items()},
            {key: value[0] for key, value in expected.items()},
        )
        for key in expected:
            self.assertAlmostEqual(actual[key][1], expected[key][1], places=9)
            self.assertAlmostEqual(actual[key][2], expected[key][2], places=9)

    def test_4x5_full_grid_and_invalid_arguments(self):
        trees = layout.generate_trees(100.0, 100.0, 4.0, 5.0, 0)
        self.assertEqual(len(trees), 25 * 20)
        with self.assertRaises(layout.LayoutError):
            layout.generate_trees(40.0, 30.0, 3.0, 4.0, 101)
        with self.assertRaises(layout.LayoutError):
            layout.generate_trees(40.0, 30.0, 2.0, 4.0, 1)
        with self.assertRaises(layout.LayoutError):
            layout.generate_trees(40.0, 30.0, 3.0, 4.0, -1)
        with self.assertRaises(layout.LayoutError):
            layout.generate_trees(40.0, 30.0, 3.0, 4.0, 1, seed=1.5)


@unittest.skip("旧 SQLite 仓储测试已由 tests.test_mysql_platform.SceneMySQLTests 取代；"
               "sqlite3 仅保留在迁移器和旧库夹具中")
class LegacySQLiteMigrationCompatibilityTests(unittest.TestCase):
    """历史测试正文保留作迁移行为参考，不参与当前运行验收。"""

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.db_path = self.root / "orchard.db"
        self.conn = scene_db.initialize_database(self.db_path)
        scene_db.import_plot(self.conn, {
            "plot_id": "P01", "name": "测试地", "area_mu": 100.0,
            "dem_source": "SYNTHETIC_TEST", "row_spacing_m": 3.0,
            "tree_spacing_m": 4.0, "tree_count": 12, "block_size": 8,
        })
        trees = layout.generate_trees(40.0, 30.0, 3.0, 4.0, 12, seed=7)
        self.rows = layout.to_tree_rows(trees, updated_at="2026-12-06T00:00:00")
        scene_db.import_trees(self.conn, self.rows)
        self.valid_id = self.rows[0]["tree_id"]

    def tearDown(self):
        self.conn.close()
        self.tempdir.cleanup()

    def test_schema_checks_foreign_keys_and_verify(self):
        self.assertEqual(len(scene_db.CORE_TABLES), 10)
        sql = scene_db.extract_schema_sql()
        for table in scene_db.CORE_TABLES:
            self.assertRegex(sql, rf"CREATE TABLE {table}\b")
        self.assertEqual(self.conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)

        bad_tree = dict(self.rows[0])
        bad_tree["tree_id"] = "R99-T99"
        bad_tree["plot_id"] = "NO_SUCH_PLOT"
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "INSERT INTO tree (tree_id,plot_id,row_no,col_no,x,y,z,height_m,"
                    "health_class,block_id,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    ("R99-T99", "NO_SUCH_PLOT", 99, 99, 1, 1, 1, 3.5, 0, "B99-99", "x"),
                )
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "INSERT INTO event(event_id,plot_id,tree_id,category,truth_label) "
                    "VALUES('EV-BAD-FK','P01','R99-T99','PEST','REAL')"
                )
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "INSERT INTO plot(plot_id,name,area_mu,dem_source) "
                    "VALUES('P-SMALL','small',1.8,'SYNTHETIC_TEST')"
                )
        report = scene_db.verify_database(self.conn)
        self.assertTrue(report["ok"])
        self.assertEqual(report["integrity_check"], ["ok"])
        self.assertEqual(report["foreign_key_violations"], [])
        self.assertEqual(report["counts"]["tree"], 12)
        self.assertEqual(report["counts"]["plot"], 1)

    def test_event_manifest_all_groups_and_missing_tree_policy(self):
        group1 = _write_json(self.root / "g1.json", {
            "lib_version": "vtest", "seed": 101, "plot_id": "P01",
            "events": [_event("EV-G1-OK", tree_id=self.valid_id),
                        _event("EV-G1-MISSING", tree_id="R99-T99")],
        })
        group2 = _write_json(self.root / "g2.json", {
            "lib_version": "vtest", "seed": 202, "plot_id": "P01",
            "events": [_event("EV-G2-XY", tree_id=None)],
        })
        manifest = _write_json(self.root / "manifest.json", {
            "lib_version": "vtest",
            "groups": [{"file": group1.name}, {"file": group2.name}],
        })
        summary = scene_db.import_events(self.conn, manifest)
        self.assertEqual(summary["events_seen"], 3)
        self.assertEqual(summary["events_inserted"], 2)
        self.assertEqual(summary["events_skipped_missing_tree"], 1)
        self.assertEqual(len(summary["source_files"]), 2)
        self.assertEqual(summary["seeds"], [101, 202])
        self.assertEqual(summary["seed"], [101, 202])
        self.assertEqual(summary["seed_count"], 2)
        self.assertEqual(summary["lib_version"], "vtest")
        self.assertEqual(summary["lib_versions"], ["vtest"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event").fetchone()[0], 2)
        seeds = dict(self.conn.execute("SELECT event_id, seed FROM event").fetchall())
        self.assertEqual(seeds["EV-G1-OK"], 101)
        self.assertEqual(seeds["EV-G2-XY"], 202)

        before = self.conn.execute("SELECT COUNT(*) FROM event").fetchone()[0]
        with self.assertRaises(scene_db.MissingTreeError):
            scene_db.import_events(
                self.conn,
                [_event("EV-STRICT", tree_id="R98-T98")],
                strict=True,
            )
        after = self.conn.execute("SELECT COUNT(*) FROM event").fetchone()[0]
        self.assertEqual(before, after)
        skipped = scene_db.import_events(
            self.conn, [_event("EV-SKIP", tree_id="R98-T98")]
        )
        self.assertEqual(skipped["events_inserted"], 0)
        self.assertEqual(skipped["events_skipped_missing_tree"], 1)

    def test_invalid_event_is_not_masked_by_missing_tree_or_skipped(self):
        cases = {
            "wrong-plot": {"plot_id": "P-OTHER"},
            "bad-category": {"category": "NOT_A_CATEGORY"},
            "bad-severity": {"severity": 9},
            "missing-category": {"category": None},
            "bad-truth": {"truth_label": "UNKNOWN"},
            "bad-disposal": {"disposal": "DONE"},
            "bad-action": {"action": "SPRAY_FOREVER"},
            "bad-status": {"status": "DONE"},
        }
        for name, changes in cases.items():
            with self.subTest(name=name):
                event = _event(f"EV-BAD-{name}", tree_id="R99-T99")
                event.update(changes)
                before = self.conn.execute("SELECT COUNT(*) FROM event").fetchone()[0]
                with self.assertRaises((scene_db.DatabaseError, sqlite3.IntegrityError)):
                    scene_db.import_events(self.conn, [event])
                after = self.conn.execute("SELECT COUNT(*) FROM event").fetchone()[0]
                self.assertEqual(before, after)

        with self.assertRaises(scene_db.DatabaseError):
            scene_db.import_events(
                self.conn, [_event("EV-NO-PLOT")], plot_id="P-MISSING"
            )

    def test_real_v1_manifest_with_4000_trees_reports_all_seeds(self):
        manifest_path = SOURCE_ROOT / "events" / "out" / "manifest_v1.json"
        if not manifest_path.is_file():
            self.skipTest("现有 events/out/manifest_v1.json 不可用")
        conn = scene_db.initialize_database(self.root / "v1.db")
        try:
            scene_db.import_plot(conn, {
                "plot_id": "P01", "name": "v1 验证", "area_mu": 100.0,
                "dem_source": "SYNTHETIC_TEST", "tree_count": 4000, "block_size": 8,
            })
            trees = layout.generate_trees(235.0, 280.0, 3.0, 4.0, 4000, seed=20261204)
            scene_db.import_trees(conn, layout.to_tree_rows(trees))
            summary = scene_db.import_events(conn, manifest_path)
            source_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            expected_seeds = list(dict.fromkeys(group["seed"] for group in source_manifest["groups"]))
            self.assertEqual(summary["lib_version"], "v1")
            self.assertEqual(summary["lib_versions"], ["v1"])
            self.assertEqual(summary["seeds"], expected_seeds)
            self.assertEqual(len(summary["seeds"]), 30)
            self.assertIsInstance(summary["seed"], list)
            self.assertEqual(summary["seed"], expected_seeds)
            self.assertEqual(summary["events_seen"], source_manifest["totals"]["events"])
            self.assertGreater(summary["events_inserted"], 0)
            self.assertGreaterEqual(summary["events_skipped_missing_tree"], 0)
            report = scene_db.verify_database(conn)
            self.assertTrue(report["ok"])
        finally:
            conn.close()


class GLBAxisTests(unittest.TestCase):
    def test_z_up_input_is_written_as_gltf_y_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "axis.glb"
            # 三个非共线点：局部 Z 高度最大，局部 Y 映射到 glTF -Z。
            positions = [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0), (7.0, 8.0, 9.0)]
            normals = [(0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)]
            glb_writer.write_glb(path, positions, [0, 1, 2], normals)
            parsed = glb_writer.parse_glb(path)
            gltf = parsed["gltf"]
            primitive = gltf["meshes"][0]["primitives"][0]
            accessor_index = primitive["attributes"]["POSITION"]
            accessor = gltf["accessors"][accessor_index]
            view = gltf["bufferViews"][accessor["bufferView"]]
            offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
            values = np.frombuffer(
                parsed["bin"], dtype="<f4", count=9, offset=offset).reshape(3, 3)
            expected = np.asarray([(x, z, -y) for x, y, z in positions], dtype=np.float32)
            np.testing.assert_allclose(values, expected)
            self.assertEqual(accessor["min"], expected.min(axis=0).tolist())
            self.assertEqual(accessor["max"], expected.max(axis=0).tolist())

            normal_index = primitive["attributes"]["NORMAL"]
            normal_accessor = gltf["accessors"][normal_index]
            normal_view = gltf["bufferViews"][normal_accessor["bufferView"]]
            normal_offset = normal_view.get("byteOffset", 0)
            actual_normals = np.frombuffer(
                parsed["bin"], dtype="<f4", count=9, offset=normal_offset).reshape(3, 3)
            expected_normals = np.asarray(
                [(nx, nz, -ny) for nx, ny, nz in normals], dtype=np.float32)
            np.testing.assert_allclose(actual_normals, expected_normals)


class OrchardCheckTests(unittest.TestCase):
    def test_check_orchard_reports_missing_asset_without_crashing(self):
        from scene import check_orchard as checker
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = {
                "tree_count": 0,
                "blocks": [],
                "assets": {"trees.csv": {"sha256": "0" * 64}},
                "parameters": {"layout_only": True},
            }
            (root / "scene_manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8")
            report = checker.check_orchard(root, verify_mysql=False)
            self.assertFalse(report["passed"])
            self.assertTrue(any("资产缺失" in e for e in report["errors"]))


class EndToEndCLITests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def _run_cli(self, out_dir: Path, *extra) -> subprocess.CompletedProcess:
        command = [
            PYTHON, "-m", "scene.build_orchard",
            "--out-dir", str(out_dir),
            "--width-m", "40", "--height-m", "30",
            "--tree-count", "20", "--seed", "20261204",
            "--synthetic-terrain", "--heightmap-size", "33",
            "--updated-at", "2026-12-06T00:00:00",
            "--no-db",
            *map(str, extra),
        ]
        return subprocess.run(
            command, cwd=SOURCE_ROOT, text=True, capture_output=True,
            encoding="utf-8", errors="replace", timeout=120,
        )

    def test_cli_glb_sdf_heightmap_and_manifest(self):
        out = self.root / "scene"
        events_path = self.root / "events.json"
        # 先取一个确定存在的树 ID；事件文件在 CLI 建库前写入。
        trees = layout.generate_trees(40.0, 30.0, 3.0, 4.0, 20, seed=20261204)
        valid_id = trees[0].tree_id
        _write_json(events_path, {
            "lib_version": "vtest", "seed": 99,
            "events": [
                _event("EV-CLI-OK", tree_id=valid_id),
                _event("EV-CLI-MISSING", tree_id="R99-T99"),
                _event("EV-CLI-XY", tree_id=None),
            ],
        })
        obstacles_path = self.root / "obstacles.csv"
        obstacles_path.write_text(
            "obstacle_id,type,x,y,radius_m,height_m,clearance_m,source\n"
            "O-001,POLE,20,15,0.3,8,5,MANUAL\n",
            encoding="utf-8",
        )

        completed = self._run_cli(out, "--obstacles", obstacles_path)
        self.assertEqual(
            completed.returncode, 0,
            msg=f"STDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}",
        )
        self.assertNotIn("Traceback", completed.stderr)
        manifest = json.loads((out / "scene_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["data_origin"], "SYNTHETIC_TEST")
        self.assertEqual(manifest["coordinate_mode"], "LOCAL_XY_ORIGIN_METADATA")
        self.assertEqual(manifest["origin_status"], "SYNTHETIC_LOCAL_ONLY")
        self.assertFalse(manifest["origin_known"])
        self.assertEqual(manifest["origin_e"], 0.0)
        self.assertEqual(manifest["origin_n"], 0.0)
        self.assertTrue(manifest["test_subset"])
        self.assertLess(manifest["geometry_area_mu"], 100.0)
        self.assertEqual(manifest["geometry"]["plot_area_mu_written"], 100.0)
        self.assertTrue(manifest["geometry"]["area_mu_is_nominal_for_schema_check"])
        self.assertEqual(manifest["tree_count"], 20)
        self.assertEqual(sum(block["tree_count"] for block in manifest["blocks"]), 20)
        self.assertEqual(manifest["block_count"], len(manifest["blocks"]))
        self.assertEqual(manifest["obstacle_count"], 1)
        self.assertNotIn("created_at", manifest)

        trees_csv = out / "trees.csv"
        csv_rows = layout.read_trees_csv(trees_csv)
        self.assertEqual(len(csv_rows), 20)
        self.assertTrue(all(row["updated_at"] == "2026-12-06T00:00:00" for row in csv_rows))

        with Image.open(out / "heightmap.png") as image:
            self.assertEqual(image.size, (33, 33))
            # Pillow 不同版本可能把 16 位灰度读成 I;16 或 I；必须同时核对
            # PNG 位深和实际像素范围，不能只依赖 mode 名称。
            self.assertIn(image.mode, {"I", "I;16", "I;16B"})
            self.assertEqual(image.format, "PNG")
            png_bytes = (out / "heightmap.png").read_bytes()
            self.assertEqual(png_bytes[24], 16, "PNG IHDR bit depth 必须为 16")
            pixels = list(image.getdata())
            self.assertTrue(all(0 <= int(value) <= 65535 for value in pixels))
            self.assertGreater(max(pixels), 0)

        # 每个块只有一个视觉 GLB、一个碰撞 GLB 和一个 SDF model。
        for block in manifest["blocks"]:
            for relative in (block["visual"], block["collision"]):
                path = out / relative
                self.assertTrue(path.is_file())
                parsed = glb_writer.parse_glb(path)
                gltf = parsed["gltf"]
                self.assertEqual(len(gltf["nodes"]), 1)
                self.assertEqual(len(gltf["meshes"]), 1)
                self.assertEqual(len(gltf["meshes"][0]["primitives"]), 1)
                primitive = gltf["meshes"][0]["primitives"][0]
                position_index = primitive["attributes"]["POSITION"]
                position_accessor = gltf["accessors"][position_index]
                self.assertEqual(len(position_accessor["min"]), 3)
                self.assertEqual(len(position_accessor["max"]), 3)
                indices = gltf["accessors"][primitive["indices"]]
                self.assertEqual(indices["componentType"], 5125)
                self.assertEqual(indices["type"], "SCALAR")
                self.assertEqual(gltf["buffers"][0]["byteLength"], len(parsed["bin"]))
                for view in gltf["bufferViews"]:
                    self.assertEqual(view["byteOffset"] % 4, 0)
                    self.assertLessEqual(
                        view["byteOffset"] + view["byteLength"],
                        gltf["buffers"][0]["byteLength"],
                    )
            self.assertIn(block["block_id"], block["visual"])
            self.assertIn("_collision.glb", block["collision"])

        sdf_path = out / "orchard.sdf"
        root = ET.parse(sdf_path).getroot()
        self.assertEqual(root.tag, "sdf")
        world = root.find("world")
        plugin_names = {plugin.attrib["filename"] for plugin in world.findall("plugin")}
        self.assertEqual(plugin_names, {
            "gz-sim-physics-system",
            "gz-sim-user-commands-system",
            "gz-sim-scene-broadcaster-system",
        })
        scene = world.find("scene")
        self.assertIsNotNone(scene.find("ambient"))
        self.assertIsNotNone(scene.find("background"))
        self.assertEqual(scene.findtext("shadows"), "true")
        models = world.findall("model")
        self.assertEqual(len(models), 1 + manifest["block_count"] + 1)
        block_models = [model for model in models if model.attrib["name"].startswith("block_")]
        self.assertEqual(len(block_models), manifest["block_count"])
        for model in block_models:
            self.assertEqual(model.findtext("static"), "true")
            self.assertEqual(len(model.findall("link/visual")), 1)
            self.assertEqual(len(model.findall("link/collision")), 1)
            pose = [float(value) for value in model.findtext("pose").split()]
            block_id = model.attrib["name"].removeprefix("block_")
            record = next(item for item in manifest["blocks"] if item["block_id"] == block_id)
            self.assertAlmostEqual(pose[0], record["cx"], places=5)
            self.assertAlmostEqual(pose[1], record["cy"], places=5)
            self.assertAlmostEqual(pose[2], record["zmin"], places=5)
        terrain_pose = world.find("model[@name='terrain']/pose").text.split()
        self.assertAlmostEqual(float(terrain_pose[0]), 20.0)
        self.assertAlmostEqual(float(terrain_pose[1]), 15.0)
        self.assertEqual(len(sdf_writer.validate_sdf_assets(sdf_path)), 2 * manifest["block_count"] + 2)

        self.assertEqual(manifest["parameters"]["database"], "SKIPPED")
        self.assertFalse((out / "orchard.db").exists())
        for relative, asset in manifest["assets"].items():
            path = out / relative
            self.assertTrue(path.is_file(), relative)
            self.assertEqual(asset["sha256"], tg.sha256_file(path))

    def test_same_seed_trees_and_manifest_core_reproducible(self):
        out1 = self.root / "run_one"
        out2 = self.root / "run_two"
        first = self._run_cli(out1)
        second = self._run_cli(out2)
        for completed in (first, second):
            self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual((out1 / "trees.csv").read_bytes(), (out2 / "trees.csv").read_bytes())
        m1 = json.loads((out1 / "scene_manifest.json").read_text(encoding="utf-8"))
        m2 = json.loads((out2 / "scene_manifest.json").read_text(encoding="utf-8"))
        for key in (
            "data_origin", "origin_e", "origin_n", "origin_known", "origin_status",
            "parameters", "geometry", "tree_count", "block_count", "layout",
            "blocks", "heightmap", "sdf", "slope", "validation",
        ):
            self.assertEqual(m1[key], m2[key], key)
        deterministic_assets = dict(m1["assets"])
        deterministic_assets2 = dict(m2["assets"])
        self.assertEqual(deterministic_assets, deterministic_assets2)
        serialized = json.dumps(m1, ensure_ascii=False)
        self.assertNotIn(str(out1), serialized)
        self.assertNotIn(str(out2), serialized)

    def test_regenerating_fewer_trees_removes_stale_block_glbs(self):
        out = self.root / "shrink"
        first = self._run_cli(out, "--tree-count", "40")
        self.assertEqual(first.returncode, 0, first.stderr)
        first_blocks = list((out / "blocks").glob("B*_visual.glb"))
        self.assertGreater(len(first_blocks), 1)

        second = self._run_cli(out, "--tree-count", "1")
        self.assertEqual(second.returncode, 0, second.stderr)
        manifest = json.loads((out / "scene_manifest.json").read_text("utf-8"))
        current_visuals = {Path(block["visual"]).name for block in manifest["blocks"]}
        on_disk_visuals = {p.name for p in (out / "blocks").glob("B*_visual.glb")}
        self.assertEqual(on_disk_visuals, current_visuals)
        self.assertEqual(len(on_disk_visuals), 1)
        self.assertFalse(any(name not in current_visuals for name in on_disk_visuals))

    def test_missing_terrain_gate_and_invalid_parameters_exit_2(self):
        out = self.root / "gate"
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = bo.main([
                "--out-dir", str(out), "--width-m", "40", "--height-m", "30",
                "--tree-count", "12",
            ])
        self.assertEqual(code, 2)
        self.assertIn("缺少地形输入", stderr.getvalue())
        self.assertFalse((out / "scene_manifest.json").exists())

        for label, extra in (
            ("bad-spacing", ["--row-spacing-m", "2"]),
            ("too-many-trees", ["--tree-count", "10000"]),
            ("bad-heightmap", ["--heightmap-size", "32"]),
        ):
            with self.subTest(label=label):
                error = io.StringIO()
                with contextlib.redirect_stderr(error):
                    exit_code = bo.main([
                        "--out-dir", str(self.root / label),
                        "--width-m", "40", "--height-m", "30",
                        "--tree-count", "12" if label != "too-many-trees" else "10000",
                        "--synthetic-terrain",
                        *extra,
                    ])
                self.assertEqual(exit_code, 2, error.getvalue())


if __name__ == "__main__":
    unittest.main()
