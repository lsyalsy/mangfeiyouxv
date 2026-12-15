#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Task 5：图库审计与预测指标的已知答案单元测试。

只在系统临时目录创建小型测试夹具；这些内容不是实拍图库，也不会写入项目
数据目录或生成模型权重。
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from perception import evaluate_predictions as ep
from perception import gallery_audit as ga


class PredictionMetricTests(unittest.TestCase):
    # 手算向量：
    # y     = [1, 0, 1, 0, 1, 0]
    # score = [.9, .8, .7, .6, .5, .4]
    # 阈值 .5：score>=.5 为 [1,1,1,1,1,0]，
    # TP=3, FP=2, TN=1, FN=0；P=3/5, R=1, F1=3/4, FPR=2/3。
    # 正例 .9/.7/.5 对负例 .8/.6/.4 的 9 个配对中，6 个为正例高分，
    # 无同分，因此 AUROC=6/9=2/3。
    Y = [1, 0, 1, 0, 1, 0]
    S = [0.9, 0.8, 0.7, 0.6, 0.5, 0.4]

    def test_known_confusion_matrix_and_formulas(self):
        result = ep.compute_binary_metrics(
            self.Y, self.S, threshold=0.5, include_threshold_curve=False
        )
        self.assertEqual(
            (result["tp"], result["fp"], result["tn"], result["fn"]),
            (3, 2, 1, 0),
        )
        self.assertEqual(result["n"], 6)
        self.assertAlmostEqual(result["precision"], 0.6, places=12)
        self.assertAlmostEqual(result["recall"], 1.0, places=12)
        self.assertAlmostEqual(result["f1"], 0.75, places=12)
        self.assertAlmostEqual(result["fpr"], 2.0 / 3.0, places=12)
        self.assertAlmostEqual(result["false_alarm_rate"], 2.0 / 3.0, places=12)
        self.assertAlmostEqual(result["auroc"], 2.0 / 3.0, places=12)

    def test_known_threshold_08(self):
        counts = ep.confusion_counts(self.Y, self.S, threshold=0.8)
        # .9 与 .8 判正：TP=1, FP=1；.6/.4 为 TN；.7/.5 为 FN。
        self.assertEqual(counts, {"tp": 1, "fp": 1, "tn": 2, "fn": 2})
        result = ep.metrics_from_counts(**counts)
        self.assertAlmostEqual(result["precision"], 0.5, places=12)
        self.assertAlmostEqual(result["recall"], 1.0 / 3.0, places=12)
        self.assertAlmostEqual(result["f1"], 0.4, places=12)
        self.assertAlmostEqual(result["fpr"], 1.0 / 3.0, places=12)

    def test_auroc_ties_use_average_ranks(self):
        # 正例分数 .8/.6，负例 .8/.4：
        # .8 正例与 .8 负例只算半个胜场，总序对得分 2.5/4=0.625。
        self.assertAlmostEqual(
            ep.auroc([1, 0, 1, 0], [0.8, 0.8, 0.6, 0.4]),
            0.625,
            places=12,
        )
        # 全部同分时 AUROC=0.5，而不是 0 或 1。
        self.assertAlmostEqual(
            ep.auroc([1, 0, 1, 0], [0.7, 0.7, 0.7, 0.7]),
            0.5,
            places=12,
        )
        self.assertEqual(ep.auroc([1, 1], [0.2, 0.1]), None)
        self.assertEqual(ep.auroc([0, 0], [0.2, 0.1]), None)

    def test_perfect_and_reversed_auroc(self):
        self.assertEqual(ep.auroc([1, 1, 0, 0], [0.9, 0.8, 0.2, 0.1]), 1.0)
        self.assertEqual(ep.auroc([1, 1, 0, 0], [0.1, 0.2, 0.8, 0.9]), 0.0)

    def test_zero_denominators_are_undefined_not_fake_zero(self):
        result = ep.compute_binary_metrics(
            [0, 0], [0.1, 0.2], threshold=0.5, include_threshold_curve=False
        )
        self.assertEqual((result["tp"], result["fp"], result["tn"], result["fn"]),
                         (0, 0, 2, 0))
        self.assertEqual(result["fpr"], 0.0)  # 有负样本且没有 FP，0 是真实值。
        self.assertIsNone(result["precision"])
        self.assertIsNone(result["recall"])
        self.assertIsNone(result["f1"])
        self.assertIsNone(result["auroc"])
        self.assertIn("precision", result["undefined_reasons"])
        self.assertIn("recall", result["undefined_reasons"])
        self.assertIn("f1", result["undefined_reasons"])
        self.assertIn("auroc", result["undefined_reasons"])

        all_positive = ep.compute_binary_metrics(
            [1, 1], [0.9, 0.8], include_threshold_curve=False
        )
        self.assertIsNone(all_positive["fpr"])
        self.assertIsNone(all_positive["auroc"])
        self.assertAlmostEqual(all_positive["recall"], 1.0)

        false_positive_only = ep.metrics_from_counts(0, 1, 1, 0)
        self.assertEqual(false_positive_only["precision"], 0.0)
        self.assertEqual(false_positive_only["fpr"], 0.5)
        self.assertIsNone(false_positive_only["recall"])
        self.assertIsNone(false_positive_only["f1"])
        self.assertEqual(
            false_positive_only["undefined_reasons"]["f1"],
            "NO_ACTUAL_POSITIVES",
        )

        empty_counts = ep.metrics_from_counts(0, 0, 0, 0)
        self.assertIsNone(empty_counts["accuracy"])
        self.assertIsNone(empty_counts["f1"])

    def test_empty_and_invalid_inputs_raise_clear_errors(self):
        with self.assertRaisesRegex(ep.PredictionDataError, "没有样本"):
            ep.compute_binary_metrics([], [])
        with self.assertRaisesRegex(ep.PredictionDataError, "长度不同"):
            ep.auroc([1, 0], [0.5])
        with self.assertRaisesRegex(ep.PredictionDataError, "必须是 0 或 1"):
            ep.auroc([1, 2], [0.5, 0.6])
        with self.assertRaisesRegex(ep.PredictionDataError, "有限数值"):
            ep.auroc([1, 0], [float("nan"), 0.5])
        with self.assertRaisesRegex(ep.PredictionDataError, "有限数值"):
            ep.confusion_counts([1, 0], [0.5, 0.4], threshold=float("inf"))

    def test_threshold_curve_coverage_and_flags(self):
        rows = ep.threshold_curve(self.Y, self.S, thresholds=[0.5, 0.8])
        by_threshold = {row["threshold"]: row for row in rows}

        row05 = by_threshold[0.5]
        # 只有 .4 低于 .5：保留 1/6，标记 5/6。
        self.assertEqual(row05["covered"], 1)
        self.assertAlmostEqual(row05["coverage"], 1.0 / 6.0, places=12)
        self.assertEqual(row05["flagged"], 5)
        self.assertAlmostEqual(row05["flag_rate"], 5.0 / 6.0, places=12)
        self.assertEqual((row05["tp"], row05["fp"], row05["tn"], row05["fn"]),
                         (3, 2, 1, 0))

        row08 = by_threshold[0.8]
        # 严格低于 .8 的有 .4/.5/.6/.7，共 4 个；.8 本身判正。
        self.assertEqual(row08["covered"], 4)
        self.assertAlmostEqual(row08["coverage"], 4.0 / 6.0, places=12)
        self.assertEqual(row08["flagged"], 2)
        self.assertEqual((row08["tp"], row08["fp"], row08["tn"], row08["fn"]),
                         (1, 1, 2, 2))

    def test_default_threshold_curve_has_each_unique_score(self):
        rows = ep.threshold_curve([1, 0], [0.5, 0.5])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["threshold"], 0.5)
        self.assertEqual(rows[0]["covered"], 0)
        self.assertEqual(rows[0]["flagged"], 2)


class PredictionCSVAndCLITests(unittest.TestCase):
    def setUp(self):
        self._tempdir = tempfile.TemporaryDirectory(
            prefix="perception-test-", dir=Path(__file__).resolve().parent
        )
        self.addCleanup(self._tempdir.cleanup)
        self.root = Path(self._tempdir.name)

    def _write_predictions(self) -> Path:
        path = self.root / "predictions.csv"
        path.write_text(
            "y_true,y_score,ood_true,ood_score\n"
            "1,0.9,1,0.8\n"
            "0,0.8,0,0.8\n"
            "1,0.7,1,0.6\n"
            "0,0.6,0,0.4\n"
            "1,0.5,,\n"
            "0,0.4,,\n",
            encoding="utf-8",
            newline="\n",
        )
        return path

    def test_csv_with_optional_ood_and_source_hash(self):
        path = self._write_predictions()
        report = ep.evaluate_csv(path, threshold=0.5)
        self.assertEqual(report["row_count"], 6)
        self.assertEqual(report["data_scope"], "CSV_PREDICTIONS_ONLY")
        self.assertEqual(report["detection"]["tp"], 3)
        self.assertAlmostEqual(report["detection"]["f1"], 0.75, places=12)
        self.assertEqual(report["ood"]["evaluated_rows"], 4)
        self.assertAlmostEqual(report["ood"]["auroc"], 0.625, places=12)
        self.assertRegex(report["source_sha256"], r"^[0-9a-f]{64}$")
        self.assertIn("threshold_curve", report["metrics"])

    def test_csv_missing_columns_empty_and_partial_ood(self):
        missing = self.root / "missing.csv"
        missing.write_text("y_true,score\n1,0.9\n", encoding="utf-8")
        with self.assertRaisesRegex(ep.PredictionDataError, "缺少必需列"):
            ep.evaluate_csv(missing)

        empty = self.root / "empty.csv"
        empty.write_text("y_true,y_score\n", encoding="utf-8")
        with self.assertRaisesRegex(ep.PredictionDataError, "没有数据行"):
            ep.evaluate_csv(empty)

        partial = self.root / "partial_ood.csv"
        partial.write_text(
            "y_true,y_score,ood_true,ood_score\n1,0.9,1,\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ep.PredictionDataError, "同时填写"):
            ep.evaluate_csv(partial)

        nonexistent = self.root / "no.csv"
        with self.assertRaisesRegex(ep.PredictionDataError, "不存在"):
            ep.evaluate_csv(nonexistent)

    def test_cli_writes_json_and_returns_zero(self):
        path = self._write_predictions()
        output = self.root / "metrics.json"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = ep.main([
                str(path), "--threshold", "0.5",
                "--thresholds", "0.5,0.8",
                "--json-report", str(output),
            ])
        self.assertEqual(code, 0)
        self.assertIn("Precision", stdout.getvalue())
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["detection"]["tp"], 3)
        self.assertEqual(len(report["detection"]["threshold_curve"]), 2)

    def test_cli_empty_csv_returns_two_and_error_json(self):
        path = self.root / "empty.csv"
        path.write_text("y_true,y_score\n", encoding="utf-8")
        output = self.root / "error.json"
        with contextlib.redirect_stderr(io.StringIO()):
            code = ep.main([str(path), "--json-report", str(output)])
        self.assertEqual(code, 2)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "ERROR")
        self.assertIn("没有数据行", report["error"])


class GalleryAuditTests(unittest.TestCase):
    def setUp(self):
        self._tempdir = tempfile.TemporaryDirectory(
            prefix="gallery-audit-test-", dir=Path(__file__).resolve().parent
        )
        self.addCleanup(self._tempdir.cleanup)
        self.root = Path(self._tempdir.name)

    def _write(self, relative: str, content: bytes | str = b"test-image") -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8", newline="\n")
        else:
            path.write_bytes(content)
        return path

    def test_empty_gallery_lists_all_default_gaps_and_missing_authorization(self):
        report = ga.audit_gallery(self.root)
        self.assertEqual(report["status"], "DATA_NOT_READY")
        self.assertFalse(report["ready_for_training"])
        self.assertEqual(report["summary"]["image_count"], 0)
        self.assertEqual(report["summary"]["instance_count"], 0)
        self.assertEqual(
            report["gaps"],
            {
                "PEST": 500,
                "DISEASE": 500,
                "GROWTH": 300,
                "FOREIGN": 200,
                "FIRE": 100,
                "OOD": 300,
                "DECOY": 0,
            },
        )
        for name in ("PEST", "DISEASE", "GROWTH", "FOREIGN", "FIRE", "OOD"):
            self.assertFalse(report["classes"][name]["satisfied"])
            self.assertEqual(report["classes"][name]["images"], 0)
            self.assertEqual(report["classes"][name]["instances"], 0)
        self.assertTrue(report["classes"]["DECOY"]["satisfied"])
        self.assertFalse(report["authorization"]["present"])
        self.assertFalse(report["authorization"]["valid"])
        self.assertEqual(report["authorization"]["issue"], "MISSING")
        self.assertIn("AUTHORIZATION_MISSING", report["issues"])
        self.assertIn("GALLERY_EMPTY", report["issues"])
        self.assertNotIn("model_metrics", report)
        self.assertIn("不代表模型指标达标", report["note"])
        # 报告必须可序列化为标准 JSON。
        json.dumps(report, ensure_ascii=False, allow_nan=False)

    def test_empty_gallery_cli_returns_one_and_writes_json(self):
        output = self.root / "audit.json"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = ga.main([str(self.root), "--json-report", str(output)])
        self.assertEqual(code, 1)
        self.assertIn("DATA_NOT_READY", stdout.getvalue())
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "DATA_NOT_READY")
        self.assertEqual(report["gaps"]["PEST"], 500)

    def test_configurable_names_instance_image_counts_and_ready(self):
        self._write("AUTHORIZATION.txt", "仅用于单元测试的授权占位文本")
        self._write("images/train/a.jpg", b"image-a")
        self._write("images/train/b.png", b"image-b")
        self._write(
            "labels/train/a.txt",
            "0 0.5 0.5 0.2 0.2\n"
            "0 0.4 0.4 0.1 0.1\n"
            "1 0.3 0.3 0.2 0.2\n",
        )
        self._write("labels/train/b.txt", "0 0.5 0.5 0.2 0.2\n")

        report = ga.audit_gallery(
            self.root,
            names=["PEST", "DISEASE", "DECOY"],
            targets={"PEST": 1, "DISEASE": 1, "DECOY": 0},
        )
        self.assertEqual(report["status"], "READY_FOR_TRAINING", report["messages"])
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(report["instances_by_class"]["PEST"], 3)
        self.assertEqual(report["instances_by_class"]["DISEASE"], 1)
        self.assertEqual(report["images_by_class"]["PEST"], 2)
        self.assertEqual(report["images_by_class"]["DISEASE"], 1)
        self.assertEqual(report["classes"]["PEST"]["images"], 2)
        self.assertEqual(report["classes"]["PEST"]["instances"], 3)
        self.assertEqual(report["summary"]["split_counts"], {"train": 2})
        self.assertEqual(report["orphan_labels"], [])
        self.assertEqual(report["images_without_labels"], [])

    def test_license_json_and_custom_names_mapping(self):
        self._write("license.json", json.dumps({"authorized": True}))
        report = ga.audit_gallery(
            self.root, names={"0": "PEST", "1": "OOD"}
        )
        self.assertTrue(report["authorization"]["valid"])
        self.assertTrue(report["checks"]["authorization_present"])
        self.assertEqual(report["classes"]["OOD"]["class_id"], 1)
        self.assertEqual(report["gaps"]["PEST"], 500)
        self.assertEqual(report["gaps"]["OOD"], 300)

    def test_orphan_label_detected(self):
        self._write("AUTHORIZATION.txt", "test")
        self._write("labels/train/orphan.txt", "0 0.5 0.5 0.2 0.2\n")
        report = ga.audit_gallery(self.root)
        self.assertIn("labels/train/orphan.txt", report["orphan_labels"])
        self.assertEqual(report["summary"]["orphan_label_count"], 1)
        self.assertIn("ORPHAN_LABELS", report["issues"])
        self.assertFalse(report["checks"]["no_orphan_labels"])

    def test_image_without_label_detected(self):
        self._write("AUTHORIZATION.txt", "test")
        self._write("images/val/unpaired.jpg", b"unpaired")
        report = ga.audit_gallery(self.root)
        self.assertIn("images/val/unpaired.jpg", report["images_without_labels"])
        self.assertIn("IMAGES_WITHOUT_LABELS", report["issues"])

    def test_duplicate_and_cross_split_hash_leak_detected(self):
        self._write("AUTHORIZATION.txt", "test")
        for split, filename in (("train", "a.jpg"), ("test", "b.jpg")):
            self._write(f"images/{split}/{filename}", b"identical-bytes")
            stem = Path(filename).stem
            self._write(
                f"labels/{split}/{stem}.txt",
                "0 0.5 0.5 0.2 0.2\n",
            )

        report = ga.audit_gallery(self.root)
        self.assertEqual(report["summary"]["duplicate_group_count"], 1)
        self.assertEqual(report["summary"]["cross_split_leak_group_count"], 1)
        self.assertTrue(report["duplicates"][0]["cross_split"])
        self.assertEqual(
            report["cross_split_leaks"][0]["splits"], ["test", "train"]
        )
        self.assertIn("DUPLICATE_IMAGES", report["issues"])
        self.assertIn("CROSS_SPLIT_LEAKS", report["issues"])
        self.assertEqual(report["status"], "DATA_NOT_READY")

    def test_same_split_duplicate_is_not_cross_split_leak(self):
        self._write("AUTHORIZATION.txt", "test")
        self._write("images/train/a.jpg", b"same")
        self._write("images/train/a_copy.jpg", b"same")
        report = ga.audit_gallery(self.root)
        self.assertEqual(report["summary"]["duplicate_group_count"], 1)
        self.assertEqual(report["summary"]["cross_split_leak_group_count"], 0)
        self.assertEqual(report["cross_split_leaks"], [])
        self.assertFalse(report["checks"]["no_duplicate_images"])
        self.assertTrue(report["checks"]["no_cross_split_leaks"])

    def test_valid_alias_counts_as_val_for_leakage(self):
        self._write("AUTHORIZATION.txt", "test")
        for split, filename in (("train", "a.jpg"), ("valid", "b.jpg")):
            self._write(f"images/{split}/{filename}", b"same-valid-bytes")
            self._write(
                f"labels/{split}/{Path(filename).stem}.txt",
                "0 0.5 0.5 0.2 0.2\n",
            )
        report = ga.audit_gallery(self.root)
        self.assertEqual(report["summary"]["split_counts"], {"train": 1, "val": 1})
        self.assertEqual(report["summary"]["cross_split_leak_group_count"], 1)
        self.assertEqual(report["cross_split_leaks"][0]["splits"], ["train", "val"])

    def test_invalid_yolo_row_and_unknown_class(self):
        self._write("AUTHORIZATION.txt", "test")
        self._write("images/train/a.jpg", b"a")
        self._write(
            "labels/train/a.txt",
            "0 0.5 0.5 0.2 0.2\n"
            "9 0.5 0.5 0.2 0.2\n"
            "0 0.5 0.5 1.5 0.2\n"
            "bad row\n",
        )
        report = ga.audit_gallery(self.root)
        self.assertFalse(report["checks"]["labels_valid"])
        self.assertIn("INVALID_LABELS", report["issues"])
        self.assertEqual(len(report["unknown_class_rows"]), 1)
        self.assertEqual(report["unknown_class_rows"][0]["class_id"], 9)
        # 只有第一行合法，PEST 实例仍被统计。
        self.assertEqual(report["instances_by_class"]["PEST"], 1)

    def test_authorization_optional_only_relaxes_authorization_gate(self):
        report = ga.audit_gallery(self.root, require_authorization=False)
        self.assertTrue(report["checks"]["authorization_present"])
        self.assertFalse(report["authorization"]["present"])
        self.assertFalse(report["ready_for_training"])
        self.assertIn("CLASS_GAP", report["issues"])

    def test_invalid_names_and_targets(self):
        with self.assertRaisesRegex(ga.GalleryAuditError, "不能为空"):
            ga.normalize_names([])
        with self.assertRaisesRegex(ga.GalleryAuditError, "重复类别名称"):
            ga.normalize_names(["PEST", "PEST"])
        with self.assertRaisesRegex(ga.GalleryAuditError, "未配置"):
            ga.audit_gallery(self.root, targets={"UNKNOWN": 1})
        with self.assertRaisesRegex(ga.GalleryAuditError, "非负整数"):
            ga.audit_gallery(self.root, targets={"PEST": -1})
        missing_root = self.root / "missing"
        with self.assertRaisesRegex(ga.GalleryAuditError, "不存在"):
            ga.audit_gallery(missing_root)

    def test_parse_target_values(self):
        self.assertEqual(
            ga.parse_target_values(["PEST=10,DISEASE=20", "FIRE=5"]),
            {"PEST": 10, "DISEASE": 20, "FIRE": 5},
        )
        with self.assertRaisesRegex(ga.GalleryAuditError, "NAME=N"):
            ga.parse_target_values(["PEST"])


if __name__ == "__main__":
    unittest.main()
