#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一验收器自身的负向测试。"""

from __future__ import annotations

import contextlib
import importlib.util
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SOURCE_ROOT / "scripts" / "verify_offline.py"
spec = importlib.util.spec_from_file_location("mango_verify_offline", SCRIPT)
verify = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(verify)


class VerifyOfflineTests(unittest.TestCase):
    def test_failing_label_returns_nonzero_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 用可导入模块名，避免 Windows 跨盘符时 unittest 转换路径失败。
            module_name = "deliberate_failing_case"
            (tmp_path / f"{module_name}.py").write_text(
                "import unittest\n"
                "class DeliberateFail(unittest.TestCase):\n"
                "    def test_fail(self):\n"
                "        self.fail('expected negative-control failure')\n",
                encoding="utf-8")
            log = tmp_path / "failure.log"
            original = verify.os.environ.get("PYTHONPATH")
            verify.os.environ["PYTHONPATH"] = os.pathsep.join(
                filter(None, [str(tmp_path), original]))
            try:
                result = verify.run_unittests(
                    sys.executable, [f"{module_name}.DeliberateFail"], log_path=log)
            finally:
                if original is None:
                    verify.os.environ.pop("PYTHONPATH", None)
                else:
                    verify.os.environ["PYTHONPATH"] = original
            self.assertFalse(result["passed"])
            self.assertNotEqual(result["exit_code"], 0)
            self.assertTrue(log.is_file())
            self.assertIn("FAIL", log.read_text(encoding="utf-8"))

    def test_partial_label_does_not_overwrite_formal_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            old_results = verify.RESULTS_DIR
            old_status = verify.STATUS_PATH
            old_log = verify.LOG_PATH
            verify.RESULTS_DIR = tmp_path
            verify.STATUS_PATH = tmp_path / "midterm_offline_status.json"
            verify.LOG_PATH = tmp_path / "offline_unittest.log"
            formal = {"overall_offline": "PASS", "marker": "do-not-overwrite"}
            verify.STATUS_PATH.write_text(json.dumps(formal), encoding="utf-8")
            before = hashlib.sha256(verify.STATUS_PATH.read_bytes()).hexdigest()
            try:
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = verify.main([
                        "--test-label", "tests.test_events.EventReproducibilityTests.test_new_manifest_config_records_tree_count",
                    ])
                self.assertEqual(code, 0, output.getvalue())
                after = hashlib.sha256(verify.STATUS_PATH.read_bytes()).hexdigest()
                self.assertEqual(before, after)
                partial_path = tmp_path / "offline_partial_status.json"
                report = json.loads(partial_path.read_text(encoding="utf-8"))
                self.assertEqual(report["overall_offline"], "PARTIAL")
                self.assertTrue(report["partial"])
                self.assertTrue(all(
                    item["status"] == "NOT_EVALUATED_SELECTED_TESTS_ONLY"
                    for item in report["acceptance_evidence"]))
                self.assertEqual(report["smoke_tests"], [])
                self.assertIn("runtime_evidence", report)
                self.assertFalse((tmp_path / "pointcloud_synthetic.json").exists())
                self.assertFalse((tmp_path / "gallery_gap.json").exists())
            finally:
                verify.RESULTS_DIR = old_results
                verify.STATUS_PATH = old_status
                verify.LOG_PATH = old_log

    def test_missing_runtime_evidence_does_not_inherit_machine_wide_conclusions(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results"
            runtime = verify.collect_runtime_evidence(results)
            blockers = {item["id"]: item for item in verify.updated_external_blockers(runtime)}
            self.assertEqual(runtime["dem"]["status"], "NOT_RECORDED")
            self.assertEqual(blockers["EXT-DEM"]["status"], "BLOCKED_EXTERNAL")
            self.assertIn("没有可核验", blockers["EXT-DEM"]["reason"])
            self.assertNotIn("已下载", blockers["EXT-DEM"]["reason"])
            self.assertEqual(blockers["EXT-GEO-REG"]["status"], "BLOCKED_EXTERNAL")
            self.assertNotIn("已有单机 SITL 证据", blockers["EXT-GEO-REG"]["reason"])
            evidence = {item["ac"]: item for item in verify.acceptance_evidence(runtime)}
            self.assertIn("EVIDENCE_MISSING", evidence["AC-2"]["status"])

    def test_dem_evidence_requires_structure_and_unconfirmed_site_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results"
            dem = results / "dem_candidate_26p5_101p7"
            dem.mkdir(parents=True)
            meta = {
                "source_status": "PUBLIC_DEM_SITE_UNCONFIRMED",
                "site_status": "SITE_UNCONFIRMED",
                "bounds_known": False,
            }
            (dem / "mango_terrain_meta.json").write_text(json.dumps(meta), encoding="utf-8")
            (dem / "check.json").write_text(json.dumps({
                "passed": True,
                "checks": [{"name": "known", "pass": True}],
            }), encoding="utf-8")
            runtime = verify.collect_runtime_evidence(results)
            self.assertEqual(runtime["dem"]["status"], "PUBLIC_DEM_PIPELINE_PASS_SITE_BLOCKED")
            blockers = {item["id"]: item for item in verify.updated_external_blockers(runtime)}
            self.assertEqual(
                blockers["EXT-DEM"]["status"], "PUBLIC_DEM_PIPELINE_PASS_SITE_BLOCKED")

            meta["bounds_known"] = True
            (dem / "mango_terrain_meta.json").write_text(json.dumps(meta), encoding="utf-8")
            runtime = verify.collect_runtime_evidence(results)
            self.assertEqual(runtime["dem"]["status"], "EVIDENCE_INCOMPLETE")
            blockers = {item["id"]: item for item in verify.updated_external_blockers(runtime)}
            self.assertEqual(blockers["EXT-DEM"]["status"], "BLOCKED_EXTERNAL")

    def test_runtime_evidence_requires_ulog_and_completion_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results"
            empty_runtime = verify.collect_runtime_evidence(results)
            empty_blockers = {
                item["id"]: item for item in verify.updated_external_blockers(empty_runtime)
            }
            self.assertEqual(empty_blockers["EXT-SITL"]["status"], "PENDING_UBUNTU")
            run = results / "sitl_runs" / "flight_square_test"
            run.mkdir(parents=True)
            summary = {"result": "PASS_SITL_SQUARE", "ulog_file": "flight.ulg"}
            (run / "flight_summary.json").write_text(json.dumps(summary), encoding="utf-8")
            (run / "offboard_node.log").write_text(
                "任务状态 RTL -> COMPLETE [rtl_landed_and_disarmed]\n", encoding="utf-8")
            runtime = verify.collect_runtime_evidence(results)
            self.assertEqual(runtime["flight"]["status"], "EVIDENCE_INCOMPLETE")
            (run / "flight.ulg").write_bytes(b"not-a-real-ulog-but-nonempty-test-marker")
            runtime = verify.collect_runtime_evidence(results)
            self.assertEqual(runtime["flight"]["status"], "PASS_SITL")

            bench_dir = results / "sitl_benchmark"
            bench_dir.mkdir(parents=True)
            row = {
                "tier": "S0", "status": "PASS", "valid": True,
                "rtf_mean": 1.0, "rtf_p10": 0.99, "measured_samples": 20,
                "min_samples": 5, "clock_seen": True, "completed": True,
                "early_terminated": False, "simulation_interrupted": False,
                "created_at": "2026-12-11T00:00:00",
            }
            (bench_dir / "S0_test_summary.json").write_text(json.dumps(row), encoding="utf-8")
            runtime = verify.collect_runtime_evidence(results)
            self.assertTrue(runtime["benchmark"]["S0"]["valid"])
            blockers = {item["id"]: item for item in verify.updated_external_blockers(runtime)}
            self.assertEqual(blockers["EXT-SITL"]["status"], "PARTIAL_SITL")
            self.assertIn("S0", blockers["EXT-RTF"]["results"])
            self.assertNotIn("只代表未解锁", blockers["EXT-RTF"]["reason"])
            self.assertIn("实际 scope", blockers["EXT-RTF"]["reason"])

            row["completed"] = False
            (bench_dir / "S0_test_summary.json").write_text(json.dumps(row), encoding="utf-8")
            runtime = verify.collect_runtime_evidence(results)
            self.assertFalse(runtime["benchmark"]["S0"]["valid"])
            blockers = {item["id"]: item for item in verify.updated_external_blockers(runtime)}
            self.assertEqual(blockers["EXT-RTF"]["status"], "PARTIAL_OR_INVALID_S0_S2")
            self.assertIn("有效等级：无", blockers["EXT-RTF"]["reason"])

    def test_three_vehicle_isolation_requires_bridge_and_three_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results"
            run = results / "multi_sitl" / "check_3_test"
            run.mkdir(parents=True)
            instances = {
                str(i): {
                    "pass": True,
                    "bridge_pose_samples": 10,
                    "expected_sysid": i + 1,
                    "status": {"system_id": i + 1, "failsafe": False},
                }
                for i in range(3)
            }
            summary = {"overall": "PASS", "readonly_bridge_pass": True,
                       "instances": instances}
            (run / "isolation_summary.json").write_text(
                json.dumps(summary), encoding="utf-8")
            runtime = verify.collect_runtime_evidence(results)
            self.assertEqual(runtime["multi"]["status"], "PASS_ISOLATION_ONLY")
            blockers = {x["id"]: x for x in verify.updated_external_blockers(runtime)}
            self.assertEqual(blockers["EXT-MULTI"]["status"], "PASS_ISOLATION_ONLY")
            self.assertIn("未验证多机起飞", blockers["EXT-MULTI"]["reason"])

            instances["2"]["bridge_pose_samples"] = 0
            (run / "isolation_summary.json").write_text(
                json.dumps(summary), encoding="utf-8")
            runtime = verify.collect_runtime_evidence(results)
            self.assertEqual(runtime["multi"]["status"], "EVIDENCE_INCOMPLETE")

            instances["2"]["bridge_pose_samples"] = 10
            instances["2"]["status"]["system_id"] = 9
            (run / "isolation_summary.json").write_text(
                json.dumps(summary), encoding="utf-8")
            runtime = verify.collect_runtime_evidence(results)
            self.assertEqual(runtime["multi"]["status"], "EVIDENCE_INCOMPLETE")

    def test_external_blockers_have_unblock_conditions(self):
        self.assertGreaterEqual(len(verify.EXTERNAL_BLOCKERS), 6)
        for item in verify.EXTERNAL_BLOCKERS:
            self.assertIn(item["status"], {"BLOCKED_EXTERNAL", "PENDING_UBUNTU"})
            self.assertTrue(item["reason"])
            self.assertTrue(item["unblock"])


if __name__ == "__main__":
    unittest.main()
