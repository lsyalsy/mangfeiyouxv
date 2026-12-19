#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一实验格式（task.json + 标准结果集）的 schema 与校验脚本单元测试。"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = SOURCE_ROOT.parent
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from experiments import validate_experiment as ve  # noqa: E402

EXAMPLES_DIR = SOURCE_ROOT / "experiments" / "examples"
SCHEMA_DIR = SOURCE_ROOT / "experiments" / "schema"
SCRIPT_PATH = SOURCE_ROOT / "experiments" / "validate_experiment.py"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ExperimentFormatTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.task_path = EXAMPLES_DIR / "sample_task.json"
        self.result_dir = self.tmp / "sample_result"
        shutil.copytree(EXAMPLES_DIR / "sample_result", self.result_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- 辅助 -----------------------------------------------------------
    def _read(self, rel: str) -> dict:
        return json.loads((self.result_dir / rel).read_text(encoding="utf-8"))

    def _write(self, rel: str, data: dict) -> None:
        (self.result_dir / rel).write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def _refresh_manifest(self) -> dict:
        manifest = self._read("manifest.json")
        metrics = self._read("metrics.json")
        trajectories = self._read("trajectories.json")
        events = self._read("events.json")
        entries = []
        for item in manifest.get("files", []):
            rel = item["path"]
            target = self.result_dir / rel
            if target.is_file():
                entries.append({
                    "path": rel,
                    "bytes": target.stat().st_size,
                    "sha256": _sha256(target),
                })
        manifest["files"] = entries
        manifest["result_summary"] = {
            "metrics_count": len(metrics.get("metrics", [])),
            "trajectory_count": len(trajectories.get("trajectories", [])),
            "event_count": len(events.get("events", [])),
        }
        self._write("manifest.json", manifest)
        return manifest

    def _assert_error_contains(self, report: dict, needle: str) -> None:
        self.assertFalse(report["ok"])
        joined = "\n".join(report["errors"])
        self.assertIn(needle, joined)

    # -- schema 与正常样例 ---------------------------------------------
    def test_schema_files_are_valid_json_and_objects(self):
        names = [
            "task.schema.json",
            "manifest.schema.json",
            "metrics.schema.json",
            "trajectories.schema.json",
            "events.schema.json",
            "checkpoint.schema.json",
        ]
        for name in names:
            schema = json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))
            self.assertEqual(schema.get("type"), "object", name)
            self.assertIn("$schema", schema, name)

    def test_sample_experiment_passes(self):
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["errors"], [])
        summary = report["summary"]
        self.assertEqual(summary["task_id"], "TASK-20261220-PLANNING-001")
        self.assertEqual(summary["run_id"], "RUN-20261220-PLANNING-001")
        self.assertEqual(summary["execution_mode"], "offline_experiment")
        self.assertFalse(summary["is_historical_replay"])
        self.assertGreaterEqual(summary["metrics_count"], 1)
        self.assertGreaterEqual(summary["trajectory_count"], 1)
        self.assertTrue(summary["checkpoint_present"])
        self.assertEqual(summary["files_checked"], 6)

    def test_task_only_passes(self):
        report = ve.validate_experiment(self.task_path, None, task_only=True)
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["summary"]["task_id"], "TASK-20261220-PLANNING-001")

    def test_checkpoint_is_optional(self):
        shutil.rmtree(self.result_dir / "checkpoint")
        manifest = self._read("manifest.json")
        manifest["files"] = [
            item for item in manifest["files"]
            if not item["path"].startswith("checkpoint/")
        ]
        self._write("manifest.json", manifest)
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self.assertTrue(report["ok"], report["errors"])
        self.assertFalse(report["summary"]["checkpoint_present"])

    # -- 任务配置负向 ---------------------------------------------------
    def test_task_missing_required_field(self):
        task = json.loads(self.task_path.read_text(encoding="utf-8"))
        del task["random_seed"]
        broken = self.tmp / "task_missing.json"
        broken.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        report = ve.validate_experiment(broken, self.result_dir)
        self._assert_error_contains(report, "random_seed")

    def test_task_wrong_type(self):
        task = json.loads(self.task_path.read_text(encoding="utf-8"))
        task["tree_count"] = "4000"
        broken = self.tmp / "task_type.json"
        broken.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        report = ve.validate_experiment(broken, self.result_dir)
        self._assert_error_contains(report, "tree_count")
        self._assert_error_contains(report, "integer")

    def test_task_invalid_execution_mode(self):
        task = json.loads(self.task_path.read_text(encoding="utf-8"))
        task["execution_mode"] = "live"
        broken = self.tmp / "task_mode.json"
        broken.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        report = ve.validate_experiment(broken, None, task_only=True)
        self._assert_error_contains(report, "execution_mode")

    # -- 结果集负向 -----------------------------------------------------
    def test_missing_required_result_file(self):
        (self.result_dir / "events.json").unlink()
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self._assert_error_contains(report, "events.json")

    def test_manifest_task_id_mismatch(self):
        manifest = self._read("manifest.json")
        manifest["task_id"] = "TASK-OTHER-999"
        self._write("manifest.json", manifest)
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self._assert_error_contains(report, "task_id")
        self._assert_error_contains(report, "不一致")

    def test_sha256_mismatch_detected(self):
        log_path = self.result_dir / "experiment.log"
        log_path.write_text(log_path.read_text(encoding="utf-8") + "tampered\n", encoding="utf-8")
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self._assert_error_contains(report, "SHA-256 不一致")

    def test_empty_log_fails(self):
        (self.result_dir / "experiment.log").write_text("  \n", encoding="utf-8")
        self._refresh_manifest()
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self._assert_error_contains(report, "日志为空")

    def test_duplicate_metric_code_fails(self):
        metrics = self._read("metrics.json")
        metrics["metrics"].append(dict(metrics["metrics"][0]))
        self._write("metrics.json", metrics)
        self._refresh_manifest()
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self._assert_error_contains(report, "指标代码重复")

    def test_result_summary_mismatch_fails(self):
        manifest = self._read("manifest.json")
        manifest["result_summary"]["event_count"] += 1
        self._write("manifest.json", manifest)
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self._assert_error_contains(report, "result_summary")
        self._assert_error_contains(report, "不一致")

    def test_trajectory_point_missing_field(self):
        trajectories = self._read("trajectories.json")
        del trajectories["trajectories"][0]["points"][0]["x"]
        self._write("trajectories.json", trajectories)
        self._refresh_manifest()
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self._assert_error_contains(report, "trajectories.schema")
        self._assert_error_contains(report, "x")

    def test_unregistered_extra_file_is_warning(self):
        (self.result_dir / "extra.txt").write_text("extra", encoding="utf-8")
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self.assertTrue(report["ok"], report["errors"])
        self.assertTrue(any("extra.txt" in item for item in report["warnings"]))

    # -- checkpoint -----------------------------------------------------
    def test_checkpoint_tampered_fails(self):
        state_path = self.result_dir / "checkpoint" / "state.json"
        state_path.write_text(state_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
        report = ve.validate_experiment(self.task_path, self.result_dir)
        self.assertFalse(report["ok"])
        joined = "\n".join(report["errors"])
        self.assertIn("SHA-256 不一致", joined)
        self.assertIn("checkpoint.files", joined)

    # -- 历史回放强制标注 -----------------------------------------------
    def test_historical_replay_requires_explicit_label(self):
        task = json.loads(self.task_path.read_text(encoding="utf-8"))
        task["execution_mode"] = "historical_replay"
        replay_task = self.tmp / "replay_task.json"
        replay_task.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        manifest = self._read("manifest.json")
        manifest["execution_mode"] = "historical_replay"
        self._write("manifest.json", manifest)
        report = ve.validate_experiment(replay_task, self.result_dir)
        self._assert_error_contains(report, "is_historical_replay")
        self._assert_error_contains(report, "历史回放")
        self._assert_error_contains(report, "replay_notice")

    def test_historical_replay_valid_marking_passes(self):
        task = json.loads(self.task_path.read_text(encoding="utf-8"))
        task["execution_mode"] = "historical_replay"
        replay_task = self.tmp / "replay_task_ok.json"
        replay_task.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        manifest = self._read("manifest.json")
        manifest["execution_mode"] = "historical_replay"
        manifest["is_historical_replay"] = True
        manifest["display_label"] = "历史回放（非实时/只读）· 示例"
        manifest["replay_source"] = "results/sitl_runs/flight_square_20261211_042211"
        manifest["replay_notice"] = "这是历史回放数据，非实时、只读，不允许下发控制指令。"
        self._write("manifest.json", manifest)
        report = ve.validate_experiment(replay_task, self.result_dir)
        self.assertTrue(report["ok"], report["errors"])
        self.assertTrue(report["summary"]["is_historical_replay"])

    def test_historical_replay_notice_must_include_readonly(self):
        task = json.loads(self.task_path.read_text(encoding="utf-8"))
        task["execution_mode"] = "historical_replay"
        replay_task = self.tmp / "replay_task_notice.json"
        replay_task.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        manifest = self._read("manifest.json")
        manifest["execution_mode"] = "historical_replay"
        manifest["is_historical_replay"] = True
        manifest["display_label"] = "历史回放（示例）"
        manifest["replay_source"] = "demo"
        manifest["replay_notice"] = "历史回放，非实时。"
        self._write("manifest.json", manifest)
        report = ve.validate_experiment(replay_task, self.result_dir)
        self._assert_error_contains(report, "只读")

    # -- CLI ------------------------------------------------------------
    def test_cli_exit_codes_and_json_report(self):
        report_path = self.tmp / "validation_report.json"
        proc = subprocess.run(
            [
                sys.executable, str(SCRIPT_PATH),
                str(self.task_path), str(self.result_dir),
                "--json-report", str(report_path),
            ],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("[PASS]", proc.stdout)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertTrue(report["ok"])

        broken = self.tmp / "broken_task.json"
        broken.write_text('{"task_id": "X"}', encoding="utf-8")
        fail = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(broken), str(self.result_dir)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(fail.returncode, 1, fail.stdout + fail.stderr)
        self.assertIn("[FAIL]", fail.stdout)

        missing = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(self.tmp / "nope.json"), str(self.result_dir)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
