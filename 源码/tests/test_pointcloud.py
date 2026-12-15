#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Task 4：点云 I/O、算法、评测和 CLI 的离线 unittest。

运行（cwd=源码）::

    python -m unittest tests.test_pointcloud -v

所有输入均在临时目录或内存中构造。合成数据只用于验证软件回归，
不构成真实果园精度证据。
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

import pointcloud
from pointcloud import cli as pc_cli
from pointcloud import evaluate as pe
from pointcloud import io as pio
from pointcloud import pipeline as pp
from pointcloud import synthetic as ps


def _tree(tree_id: str, x: float, y: float, height: float, crown: float = 2.0):
    return {
        "tree_id": tree_id,
        "x": x,
        "y": y,
        "z": 100.0,
        "height_m": height,
        "crown_diam_m": crown,
        "crown_volume_m3": 4.0,
    }


def _write_binary_ply(path: Path, endian: str = "little") -> None:
    prefix = "<" if endian == "little" else ">"
    fmt = "binary_little_endian" if endian == "little" else "binary_big_endian"
    points = [(0.0, 1.0, 2.0), (3.0, 4.0, 5.0), (6.0, 7.0, 8.0)]
    header = (
        "ply\n"
        f"format {fmt} 1.0\n"
        "element vertex 3\n"
        "property float x\n"
        "property float y\n"
        "property float z\n"
        "end_header\n"
    ).encode("ascii")
    payload = b"".join(struct.pack(prefix + "fff", *xyz) for xyz in points)
    path.write_bytes(header + payload)


class PointCloudIOTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_xyz_reads_comments_and_hash(self):
        path = self.root / "cloud.xyz"
        path.write_text(
            "# synthetic test comment\n"
            "0 1 2\n"
            "3 4 5\n"
            "6 7 8 extra columns are allowed\n",
            encoding="utf-8",
        )
        cloud = pio.read_point_cloud(path)
        self.assertEqual(cloud.points.shape, (3, 3))
        self.assertEqual(cloud.points[1].tolist(), [3.0, 4.0, 5.0])
        self.assertEqual(cloud.source_hash, pio.hash_file(path))
        self.assertEqual(len(cloud.source_hash), 64)
        self.assertEqual(cloud.source, "REAL_DATA")

    def test_csv_header_and_reordered_columns(self):
        path = self.root / "cloud.csv"
        path.write_text(
            "label,z,y,x\n"
            "a,2.5,1.5,0.5\n"
            "b,5.0,4.0,3.0\n",
            encoding="utf-8",
        )
        cloud = pio.read_point_cloud(path)
        np.testing.assert_allclose(
            cloud.points, [[0.5, 1.5, 2.5], [3.0, 4.0, 5.0]]
        )

    def test_ply_ascii_little_and_big_endian(self):
        ascii_path = self.root / "ascii.ply"
        pio.write_ply_ascii(ascii_path, [[0, 1, 2], [3, 4, 5]])
        ascii_cloud = pio.read_point_cloud(ascii_path)
        np.testing.assert_allclose(ascii_cloud.points, [[0, 1, 2], [3, 4, 5]])

        for endian in ("little", "big"):
            with self.subTest(endian=endian):
                path = self.root / f"{endian}.ply"
                _write_binary_ply(path, endian)
                cloud = pio.read_point_cloud(path)
                self.assertEqual(cloud.points.shape, (3, 3))
                np.testing.assert_allclose(cloud.points[2], [6, 7, 8])
                self.assertEqual(cloud.metadata["ply_format"], f"binary_{endian}_endian")

    def test_missing_file_and_unsupported_extension_are_readable(self):
        with self.assertRaisesRegex(pio.PointCloudError, "不存在"):
            pio.read_point_cloud(self.root / "missing.xyz")
        path = self.root / "cloud.las"
        path.write_bytes(b"not a real las file")
        if importlib.util.find_spec("laspy") is None:
            with self.assertRaises(pio.OptionalDependencyError) as context:
                pio.read_point_cloud(path)
            self.assertIn("laspy", str(context.exception))
            self.assertIn("pip install", str(context.exception))
        unsupported = self.root / "cloud.obj"
        unsupported.write_text("v 0 0 0\n", encoding="utf-8")
        with self.assertRaisesRegex(pio.PointCloudError, "不支持"):
            pio.read_point_cloud(unsupported)

    def test_empty_nan_inf_bad_shape_and_bad_row(self):
        for points in (np.empty((0, 3)), [[1, 2]], [[1, 2, np.nan]], [[1, np.inf, 3]]):
            with self.subTest(points=points):
                with self.assertRaises(pio.PointCloudError):
                    pio.validate_points(points)

        empty_file = self.root / "empty.xyz"
        empty_file.write_text("# only comment\n", encoding="utf-8")
        with self.assertRaisesRegex(pio.PointCloudError, "为空"):
            pio.read_point_cloud(empty_file)

        bad_row = self.root / "bad.csv"
        bad_row.write_text("x,y,z\n0,1,2\n3,oops,5\n", encoding="utf-8")
        with self.assertRaisesRegex(pio.PointCloudError, "非数值"):
            pio.read_point_cloud(bad_row)

        bad_header = self.root / "bad_header.csv"
        bad_header.write_text("east,north,height\n0,1,2\n", encoding="utf-8")
        # east/north 是受支持别名，height 也是 z 别名。
        self.assertEqual(pio.read_point_cloud(bad_header).points.shape, (1, 3))
        unknown_header = self.root / "unknown.csv"
        unknown_header.write_text("a,b,c\n0,1,2\n", encoding="utf-8")
        with self.assertRaisesRegex(pio.PointCloudError, "表头"):
            pio.read_point_cloud(unknown_header)


class PreprocessAndGroundTests(unittest.TestCase):
    def test_voxel_downsample_averages_and_preserves_extent(self):
        points = np.array(
            [[0.0, 0.0, 0.0], [0.01, 0.0, 0.02], [1.0, 1.0, 1.0]]
        )
        downsampled = pp.voxel_downsample(points, 0.1)
        self.assertEqual(downsampled.shape, (2, 3))
        np.testing.assert_allclose(downsampled[0], [0.005, 0.0, 0.01])
        np.testing.assert_allclose(downsampled[1], [1.0, 1.0, 1.0])
        self.assertEqual(pp.voxel_downsample(points, 0).shape, points.shape)

    def test_statistical_and_radius_filters_remove_isolated_point(self):
        rng = np.random.default_rng(42)
        grid = np.array(
            [[x, y, 0.0] for x in np.linspace(0, 1, 6) for y in np.linspace(0, 1, 6)]
        )
        points = np.vstack((grid, [[20.0, 20.0, 0.0]]))
        statistical, info = pp.statistical_outlier_mask(points, k=4, std_ratio=1.0)
        self.assertFalse(statistical[-1])
        self.assertGreaterEqual(info["removed"], 1)
        filtered = pp.remove_statistical_outliers(points, k=4, std_ratio=1.0)
        self.assertLess(len(filtered), len(points))

        radius, _ = pp.radius_outlier_mask(points, radius=0.2, min_neighbors=2)
        self.assertFalse(radius[-1])
        radius_filtered = pp.remove_radius_outliers(points, radius=0.2, min_neighbors=2)
        self.assertLess(len(radius_filtered), len(points))
        self.assertTrue(np.all(np.isfinite(radius_filtered)))

    def test_ransac_and_quantile_ground_models_known_plane(self):
        rng = np.random.default_rng(7)
        x = rng.uniform(-5, 5, 500)
        y = rng.uniform(-5, 5, 500)
        z = 100 + 0.02 * x - 0.01 * y + rng.normal(0, 0.005, 500)
        points = np.column_stack((x, y, z))

        ransac, inliers = pp.ground_ransac(points, 0.03, 100)
        self.assertGreater(np.mean(inliers), 0.95)
        self.assertAlmostEqual(ransac.ground_z(2.0, 3.0), 100.01, delta=0.01)
        normalized, _ = pp.normalize_ground(points, "ransac", distance_threshold=0.03)
        self.assertLess(float(np.median(normalized[:, 2])), 0.005)

        quantile = pp.ground_quantile_grid(points, cell_size=2.0, quantile=0.1)
        self.assertAlmostEqual(quantile.ground_z(2.0, 3.0), 100.01, delta=0.03)
        normalized_q, _ = pp.normalize_ground(
            points, "quantile", cell_size=2.0, quantile=0.1
        )
        # q=0.10 是低分位地面估计，在有坡度的格网内会略低于中位地面；
        # 这里验证的是格网插值没有明显粗差，而不是要求它等于中位数。
        self.assertLess(abs(float(np.median(normalized_q[:, 2]))), 0.03)
        self.assertLess(float(np.quantile(np.abs(normalized_q[:, 2]), 0.95)), 0.06)

    def test_only_ground_raises_no_trees(self):
        rng = np.random.default_rng(1)
        ground = np.column_stack(
            (rng.uniform(0, 10, 100), rng.uniform(0, 10, 100), np.zeros(100))
        )
        with self.assertRaisesRegex(pp.NoTreesDetectedError, "高于地面|没有"):
            pp.run_pipeline(ground, {"statistical_filter": False})

    def test_invalid_config_and_nonfinite_points(self):
        with self.assertRaisesRegex(pp.PipelineError, "未知"):
            pp.make_config({"not_a_parameter": 1})
        with self.assertRaises(pp.PipelineError):
            pp.make_config({"voxel_size": -1})
        with self.assertRaises(pio.PointCloudError):
            pp.run_pipeline([[0, 0, 0], [1, 1, np.nan]])


class SyntheticAndPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene = ps.generate_synthetic_orchard(rows=4, cols=4, seed=20261204)
        cls.cloud = cls.scene.to_point_cloud()
        cls.report = pp.run_pipeline(cls.cloud)
        cls.evaluation = pe.evaluate_matches(
            cls.report["trees"],
            cls.scene.trees,
            input_sha256=cls.cloud.source_hash,
            data_origin=ps.SYNTHETIC_TEST,
        )

    def test_synthetic_is_deterministic_and_labeled(self):
        second = ps.generate_synthetic_orchard(rows=4, cols=4, seed=20261204)
        np.testing.assert_array_equal(self.scene.points, second.points)
        np.testing.assert_array_equal(self.scene.labels, second.labels)
        self.assertEqual(self.scene.trees, second.trees)
        self.assertEqual(self.scene.input_sha256, second.input_sha256)
        self.assertEqual(len(self.scene.trees), 16)
        self.assertEqual(self.scene.labels.shape, (len(self.scene.points),))
        self.assertTrue(set(np.unique(self.scene.labels)) >= set(range(1, 17)))
        self.assertTrue(all(t["source"] == "SYNTHETIC_TEST" for t in self.scene.trees))

    def test_ac4_f1_height_threshold_and_marker(self):
        counts = self.evaluation["counts"]
        self.assertEqual((counts["tp"], counts["fp"], counts["fn"]), (16, 0, 0))
        self.assertGreaterEqual(self.evaluation["f1"], 0.90)
        median_relative = self.evaluation["height_error"]["median_relative_error"]
        self.assertLessEqual(median_relative, 0.10)
        self.assertEqual(self.evaluation["data_origin"], "SYNTHETIC_TEST")
        self.assertEqual(self.evaluation["test_marker"], "SYNTHETIC_TEST")
        self.assertEqual(self.evaluation["synthetic_test"]["marker"], "SYNTHETIC_TEST")
        self.assertTrue(self.evaluation["synthetic_test"]["passed"])
        self.assertEqual(self.evaluation["synthetic_test"]["status"], "SYNTHETIC_TEST_PASS")
        self.assertIn("不是真实果园精度", self.evaluation["synthetic_test"]["warning"])

    def test_per_tree_schema_fields_matches_and_hash(self):
        trees = self.report["trees"]
        self.assertEqual(len(trees), 16)
        for tree in trees:
            for field in (
                "tree_id",
                "x",
                "y",
                "z",
                "height_m",
                "crown_diam_m",
                "crown_volume_m3",
                "height",
                "crown_diam",
                "crown_volume",
                "point_count",
            ):
                self.assertIn(field, tree)
                if field != "tree_id":
                    self.assertTrue(np.isfinite(float(tree[field])), field)
            self.assertGreater(tree["height_m"], 1.8)
            self.assertGreater(tree["crown_diam_m"], 0.5)
            self.assertGreater(tree["crown_volume_m3"], 0)
            self.assertIn(tree["crown_volume_method"], {"convex_hull", "ellipsoid_range_fallback"})

        self.assertEqual(len(self.evaluation["matches"]), 16)
        self.assertEqual(len(self.evaluation["false_positives"]), 0)
        self.assertEqual(len(self.evaluation["false_negatives"]), 0)
        for match in self.evaluation["matches"]:
            self.assertEqual(match["status"], "TP")
            self.assertLessEqual(match["horizontal_distance_m"], 2.0)
            self.assertIn("truth_tree_id", match)
            self.assertIn("predicted_tree_id", match)
            self.assertIn("height_relative_error", match)
            self.assertIn("crown_diam_abs_error_m", match)

        self.assertEqual(self.report["input_sha256"], self.cloud.source_hash)
        self.assertEqual(self.evaluation["input_sha256"], self.cloud.source_hash)
        self.assertEqual(self.report["data_origin"], "SYNTHETIC_TEST")
        # 报告必须全部可 JSON 序列化，供统一 verify_offline 保存。
        json.dumps(self.report, ensure_ascii=False)
        json.dumps(self.evaluation, ensure_ascii=False)

    def test_quantile_ground_path_also_detects_trees(self):
        scene = ps.generate_synthetic_orchard(rows=3, cols=3, seed=11)
        report = pp.run_pipeline(
            scene.points,
            {
                "ground_method": "quantile",
                "ground_cell_size": 1.5,
                "ground_quantile": 0.08,
            },
            source="SYNTHETIC_TEST",
        )
        result = pe.evaluate_matches(
            report["trees"], scene.trees, data_origin="SYNTHETIC_TEST"
        )
        self.assertEqual(report["ground"]["method"], "quantile")
        self.assertGreaterEqual(result["f1"], 0.90)
        self.assertLessEqual(result["height_error"]["median_relative_error"], 0.10)

    def test_real_data_never_claims_external_accuracy(self):
        # 使用完整合成坐标但显式标记 REAL_DATA，仅验证状态字段，不冒充真实结果。
        real_report = pp.run_pipeline(self.cloud.points, source="REAL_DATA")
        self.assertEqual(real_report["real_world_accuracy_status"], "BLOCKED_EXTERNAL")
        evaluation = pe.evaluate_matches(
            real_report["trees"], self.scene.trees, data_origin="REAL_DATA"
        )
        self.assertIsNone(evaluation["synthetic_test"])
        self.assertEqual(evaluation["external_validation"]["status"], "BLOCKED_EXTERNAL")
        self.assertIn("不能宣称真实精度", evaluation["accuracy_warning"])


class EvaluationTests(unittest.TestCase):
    def test_perfect_matching_and_median_relative_errors(self):
        truth = [
            _tree("T1", 0, 0, 2.0),
            _tree("T2", 10, 0, 4.0),
            _tree("T3", 20, 0, 5.0),
        ]
        predictions = [
            _tree("P1", 0.1, 0, 2.2),
            _tree("P2", 10.1, 0, 3.6),
            _tree("P3", 20.1, 0, 4.5),
        ]
        result = pe.evaluate_matches(predictions, truth, match_distance_m=0.5)
        self.assertEqual(result["counts"], {"truth": 3, "predicted": 3, "tp": 3, "fp": 0, "fn": 0})
        self.assertAlmostEqual(result["precision"], 1.0)
        self.assertAlmostEqual(result["recall"], 1.0)
        self.assertAlmostEqual(result["f1"], 1.0)
        self.assertAlmostEqual(
            result["height_error"]["median_relative_error"], 0.10, places=12
        )
        self.assertEqual(len(result["matches"]), 3)
        # 未指定来源时保留合成测试安全默认；真实调用方必须显式传 REAL_DATA。
        self.assertEqual(result["data_origin"], "SYNTHETIC_TEST")
        self.assertTrue(result["synthetic_test"]["passed"])

    def test_f1_formula_and_unmatched_details(self):
        truth = [_tree("T1", 0, 0, 3), _tree("T2", 10, 0, 3), _tree("T3", 20, 0, 3)]
        predictions = [_tree("P1", 0.2, 0, 3), _tree("PX", 50, 50, 3)]
        result = pe.evaluate_matches(predictions, truth, match_distance_m=1.0)
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (1, 1, 2))
        self.assertAlmostEqual(result["precision"], 0.5)
        self.assertAlmostEqual(result["recall"], 1.0 / 3.0)
        self.assertAlmostEqual(result["f1"], 0.4, places=12)
        self.assertEqual(result["false_positives"][0]["status"], "FP")
        self.assertEqual({item["truth_tree_id"] for item in result["false_negatives"]}, {"T2", "T3"})

    def test_distance_gate_and_hungarian_one_to_one(self):
        truth = [_tree("A", 0, 0, 3), _tree("B", 2.0, 0, 3)]
        # 两个预测都离 A 更近，但匈牙利分配必须保证一株真值至多一个预测。
        predictions = [_tree("P1", 0.2, 0, 3), _tree("P2", 1.8, 0, 3)]
        result = pe.evaluate_matches(predictions, truth, match_distance_m=2.0)
        self.assertEqual(result["tp"], 2)
        self.assertEqual(len({m["truth_tree_id"] for m in result["matches"]}), 2)
        self.assertEqual(len({m["predicted_tree_id"] for m in result["matches"]}), 2)

        gated = pe.evaluate_matches(
            [_tree("far", 100, 100, 3)], truth[:1], match_distance_m=2.0
        )
        self.assertEqual((gated["tp"], gated["fp"], gated["fn"]), (0, 1, 1))
        self.assertEqual(gated["matches"], [])

    def test_empty_truth_and_bad_distance_rejected(self):
        with self.assertRaises(pe.EvaluationError):
            pe.evaluate_matches([], [])
        with self.assertRaises(pe.EvaluationError):
            pe.evaluate_matches([], [_tree("T", 0, 0, 3)], match_distance_m=0)
        bad = [_tree("P", 0, 0, 3)]
        bad[0]["height_m"] = float("nan")
        with self.assertRaisesRegex(pe.EvaluationError, "NaN/Inf"):
            pe.evaluate_matches(bad, [_tree("T", 0, 0, 3)])

    def test_synthetic_failure_status_is_not_hidden(self):
        truth = [_tree("T1", 0, 0, 3), _tree("T2", 10, 0, 3)]
        result = pe.evaluate_matches(
            [], truth, data_origin="SYNTHETIC_TEST", input_sha256="abc"
        )
        self.assertEqual(result["f1"], 0.0)
        self.assertFalse(result["synthetic_test"]["passed"])
        self.assertEqual(result["synthetic_test"]["status"], "SYNTHETIC_TEST_FAIL")
        self.assertEqual(result["input_sha256"], "abc")


class CLITests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_synthetic_cli_writes_traceable_report(self):
        output = self.root / "synthetic.json"
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = pc_cli.main(
                ["synthetic", "--rows", "2", "--cols", "2", "--output", str(output)]
            )
        self.assertEqual(code, 0, stderr.getvalue())
        self.assertIn("SYNTHETIC_TEST", stdout.getvalue())
        payload = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(payload["data_origin"], "SYNTHETIC_TEST")
        self.assertEqual(payload["test_marker"], "SYNTHETIC_TEST")
        self.assertEqual(len(payload["input_sha256"]), 64)
        self.assertGreaterEqual(payload["f1"], 0.90)
        self.assertLessEqual(payload["height_error"]["median_relative_error"], 0.10)
        self.assertTrue(payload["synthetic_test"]["passed"])
        self.assertEqual(len(payload["matches"]), payload["tp"])
        self.assertEqual(payload["real_world_accuracy_status"], "BLOCKED_EXTERNAL")

    def test_real_cli_xyz_and_truth(self):
        scene = ps.generate_synthetic_orchard(rows=2, cols=2, seed=5)
        xyz = self.root / "real_looking_input.xyz"
        # 文件名不改变来源：real 模式始终标记 REAL_DATA，且本测试不声称实拍。
        xyz.write_text(
            "\n".join(f"{x:.10f} {y:.10f} {z:.10f}" for x, y, z in scene.points),
            encoding="utf-8",
        )
        truth = self.root / "truth.json"
        truth.write_text(json.dumps({"trees": scene.trees}), encoding="utf-8")
        output = self.root / "real.json"
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = pc_cli.main(
                [
                    "real",
                    str(xyz),
                    "--truth",
                    str(truth),
                    "--output",
                    str(output),
                ]
            )
        self.assertEqual(code, 0, stderr.getvalue())
        payload = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(payload["data_origin"], "REAL_DATA")
        self.assertEqual(payload["input_sha256"], pio.hash_file(xyz))
        self.assertIn("matches", payload)
        self.assertEqual(payload["real_world_accuracy_status"], "BLOCKED_EXTERNAL")
        self.assertEqual(
            payload["external_validation"]["status"], "BLOCKED_EXTERNAL"
        )

    def test_missing_empty_and_invalid_rows_return_nonzero(self):
        missing_stdout, missing_stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(missing_stdout), contextlib.redirect_stderr(missing_stderr):
            code = pc_cli.main(["real", str(self.root / "missing.ply")])
        self.assertEqual(code, 2)
        self.assertIn("不存在", missing_stderr.getvalue())

        empty = self.root / "empty.csv"
        empty.write_text("x,y,z\n", encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            code = pc_cli.main(["real", str(empty)])
        self.assertEqual(code, 2)
        self.assertIn("为空", stderr.getvalue())

        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            code = pc_cli.main(["synthetic", "--rows", "0"])
        self.assertEqual(code, 2)
        self.assertIn("rows/cols", stderr.getvalue())

    def test_cli_no_trees_and_illegal_coordinates_return_nonzero(self):
        ground = self.root / "ground_only.xyz"
        rng = np.random.default_rng(99)
        ground.write_text(
            "\n".join(
                f"{x:.6f} {y:.6f} 100.0"
                for x, y in rng.uniform(0, 10, (120, 2))
            ),
            encoding="utf-8",
        )
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            code = pc_cli.main(
                ["real", str(ground), "--no-statistical-filter"]
            )
        self.assertEqual(code, 2)
        self.assertRegex(stderr.getvalue(), "未检测到|没有高于地面")

        nan_cloud = self.root / "nan.xyz"
        nan_cloud.write_text("0 0 1\n1 1 nan\n2 2 3\n", encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            code = pc_cli.main(["real", str(nan_cloud)])
        self.assertEqual(code, 2)
        self.assertIn("NaN/Inf", stderr.getvalue())

    def test_package_level_imports_for_unified_verify(self):
        # verify_offline 可仅 import pointcloud 后调用这些稳定入口。
        for name in (
            "read_point_cloud",
            "generate_synthetic_orchard",
            "run_pipeline",
            "evaluate_matches",
            "main",
        ):
            self.assertTrue(callable(getattr(pointcloud, name)))
        self.assertEqual(pointcloud.SYNTHETIC_TEST, "SYNTHETIC_TEST")


if __name__ == "__main__":
    unittest.main()
