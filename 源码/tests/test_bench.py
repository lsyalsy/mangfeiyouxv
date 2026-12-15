#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""性能基线汇总与出图退出码的离线测试。"""

from __future__ import annotations

import contextlib
import csv
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SOURCE_ROOT = Path(__file__).resolve().parents[1]


def load(name: str, relative: str):
    path = SOURCE_ROOT / relative
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# bench_recorder 顶层导入 rclpy/psutil，当前 Windows 无 rclpy；测试只加载
# summarize/percentile 所在源码，用桩模块隔离 ROS 依赖。
import types

rclpy = types.ModuleType("rclpy")
rclpy_node = types.ModuleType("rclpy.node")
rclpy_node.Node = object
rclpy.node = rclpy_node
rosgraph = types.ModuleType("rosgraph_msgs")
rosgraph_clock = types.ModuleType("rosgraph_msgs.msg")
rosgraph_clock.Clock = object
rosgraph.msg = rosgraph_clock
sys.modules.setdefault("rclpy", rclpy)
sys.modules.setdefault("rclpy.node", rclpy_node)
sys.modules.setdefault("rosgraph_msgs", rosgraph)
sys.modules.setdefault("rosgraph_msgs.msg", rosgraph_clock)

recorder = load("mango_bench_recorder_test", "bench/bench_recorder.py")
plot = load("mango_plot_envelope_test", "bench/plot_envelope.py")


def rtf_row(rtf, elapsed=30.0):
    return {
        "elapsed_s": elapsed, "sim_time_s": elapsed * rtf if rtf != "" else "",
        "rtf": rtf, "cpu_pct": 10.0, "mem_used_mb": 1000.0,
        "gpu_util_pct": "", "gpu_mem_mb": "",
    }


def write_summary(root: Path, tier: str, status: str, rtf_mean,
                  created_at: str = "2026-12-10T00:00:00", **extra) -> None:
    passed = status == "PASS"
    row = {
        "tier": tier, "created_at": created_at, "status": status,
        "valid": status in {"PASS", "FAIL"},
        "exit_code": {"PASS": 0, "FAIL": 1, "INVALID": 2}[status],
        "rtf_mean": rtf_mean, "rtf_p10": rtf_mean, "rtf_min": rtf_mean,
        "target_rtf": 0.9, "clock_seen": status != "INVALID",
        "completed": status != "INVALID", "early_terminated": False,
        "cpu_mean_pct": 20, "cpu_max_pct": 30, "mem_peak_mb": 1000,
        "gpu_util_mean_pct": None, "gpu_mem_peak_mb": None,
        "passed": passed, "notes": "" if status != "INVALID" else "无效运行",
    }
    row.update(extra)
    (root / f"{tier}_summary.json").write_text(
        json.dumps(row), encoding="utf-8")


class BenchTests(unittest.TestCase):
    def summarize_one(self, rtf=0.95, clock_seen=True, row_elapsed=30.0, **kwargs):
        return recorder.summarize(
            [rtf_row(rtf, elapsed=row_elapsed)],
            20.0, "S0", 0.9, 30.0, clock_seen, **kwargs)

    def test_no_clock_is_invalid_exit_2_and_null_mean(self):
        summary = self.summarize_one(rtf="", clock_seen=False)
        self.assertFalse(summary["valid"])
        self.assertEqual(summary["status"], "INVALID")
        self.assertEqual(summary["exit_code"], 2)
        self.assertFalse(summary["passed"])
        self.assertIsNone(summary["rtf_mean"])
        self.assertIn("未收到 /clock", summary["notes"])

    def test_clock_with_low_rtf_is_measured_fail_exit_1(self):
        summary = self.summarize_one(rtf=0.7)
        self.assertTrue(summary["valid"])
        self.assertEqual(summary["status"], "FAIL")
        self.assertEqual(summary["exit_code"], 1)
        self.assertFalse(summary["passed"])
        self.assertAlmostEqual(summary["rtf_mean"], 0.7)

    def test_clock_with_high_rtf_is_pass_exit_0(self):
        summary = self.summarize_one(rtf=0.95)
        self.assertTrue(summary["valid"])
        self.assertEqual(summary["status"], "PASS")
        self.assertEqual(summary["exit_code"], 0)
        self.assertTrue(summary["passed"])
        self.assertAlmostEqual(summary["rtf_mean"], 0.95)

    def test_early_termination_is_invalid_even_with_high_rtf(self):
        for kwargs in ({"interrupted": True}, {"completed": False},
                       {"early_terminated": True},
                       {"simulation_interrupted": True}):
            with self.subTest(**kwargs):
                summary = self.summarize_one(rtf=0.99, **kwargs)
                self.assertFalse(summary["valid"])
                self.assertEqual(summary["status"], "INVALID")
                self.assertEqual(summary["exit_code"], 2)
                self.assertFalse(summary["passed"])
                self.assertIsNone(summary["rtf_mean"])

    def test_insufficient_measured_samples_is_invalid(self):
        summary = self.summarize_one(rtf=0.99, row_elapsed=10.0)
        self.assertEqual(summary["measured_samples"], 0)
        self.assertEqual(summary["status"], "INVALID")
        self.assertEqual(summary["exit_code"], 2)
        self.assertIsNone(summary["rtf_mean"])

    def test_keyboard_interrupt_main_writes_invalid_and_returns_2(self):
        class FakeNode:
            last_clock_wall = None
            clock_regressed = False

            def destroy_node(self):
                pass

        def interrupt(*args, **kwargs):
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "S0_interrupted"
            with mock.patch.object(recorder, "Recorder", FakeNode), \
                    mock.patch.object(recorder.rclpy, "init", create=True), \
                    mock.patch.object(recorder.rclpy, "spin_once", interrupt, create=True), \
                    mock.patch.object(recorder.rclpy, "ok", return_value=True, create=True), \
                    mock.patch.object(recorder.rclpy, "shutdown", create=True), \
                    mock.patch.object(recorder.psutil, "cpu_percent", return_value=0.0), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = recorder.main([
                    "--tier", "S0", "--duration", "30", "--warmup", "0",
                    "--out", str(out), "--no-gpu",
                ])
            self.assertEqual(code, 2)
            summary = json.loads(Path(str(out) + "_summary.json").read_text("utf-8"))
            self.assertEqual(summary["status"], "INVALID")
            self.assertTrue(summary["early_terminated"])
            self.assertFalse(summary["completed"])
            self.assertFalse(summary["passed"])

    def test_main_full_duration_with_rows_but_no_clock_returns_2(self):
        class FakeNode:
            last_clock_wall = None
            clock_regressed = False

            def sample(self, use_gpu):
                return {
                    "sim_time_s": "", "rtf": "", "cpu_pct": 10.0,
                    "mem_used_mb": 1000.0, "gpu_util_pct": "", "gpu_mem_mb": "",
                }

            def destroy_node(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "S0_no_clock"
            with mock.patch.object(recorder, "Recorder", FakeNode), \
                    mock.patch.object(recorder.rclpy, "init", create=True), \
                    mock.patch.object(recorder.rclpy, "spin_once", create=True), \
                    mock.patch.object(recorder.rclpy, "ok", return_value=True, create=True), \
                    mock.patch.object(recorder.rclpy, "shutdown", create=True), \
                    mock.patch.object(recorder.psutil, "cpu_percent", return_value=0.0), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = recorder.main([
                    "--tier", "S0", "--duration", "0.25", "--warmup", "0",
                    "--interval", "0.1", "--clock-timeout", "10",
                    "--out", str(out), "--no-gpu",
                ])
            self.assertEqual(code, 2)
            summary = json.loads(Path(str(out) + "_summary.json").read_text("utf-8"))
            self.assertGreater(summary["samples"], 0)
            self.assertTrue(summary["completed"])
            self.assertFalse(summary["early_terminated"])
            self.assertEqual(summary["status"], "INVALID")

    def run_plot(self, root: Path, extra_args=None):
        original_plot = plot.plot
        plotted = []
        plot.plot = lambda data, path: (plotted.append(data), path.write_bytes(b"fake-png"))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                code = plot.main([str(root), "--out", str(root / "x.png")]
                                 + list(extra_args or []))
        finally:
            plot.plot = original_plot
        return code, plotted

    def test_plot_mixed_invalid_fail_pass_returns_1_and_csv_statuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_summary(root, "S0", "PASS", 0.95)
            write_summary(root, "S1", "FAIL", 0.70)
            write_summary(root, "S2", "INVALID", None)
            code, plotted = self.run_plot(root)
            self.assertEqual(code, 1)
            self.assertEqual([row["status"] for row in plotted[0]],
                             ["PASS", "FAIL", "INVALID"])
            self.assertIsNone(plotted[0][2]["rtf_mean"])
            with (root / "summary_table.csv").open(encoding="utf-8", newline="") as handle:
                rows = {row["tier"]: row for row in csv.DictReader(handle)}
            self.assertEqual(rows["S0"]["status"], "PASS")
            self.assertEqual(rows["S0"]["valid"], "True")
            self.assertEqual(rows["S1"]["status"], "FAIL")
            self.assertEqual(rows["S1"]["exit_code"], "1")
            self.assertEqual(rows["S2"]["status"], "INVALID")
            self.assertEqual(rows["S2"]["valid"], "False")
            self.assertEqual(rows["S2"]["exit_code"], "2")
            self.assertEqual(rows["S2"]["rtf_mean"], "")

    def test_plot_invalid_only_returns_2_and_all_pass_returns_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_summary(root, "S0", "INVALID", None)
            code, _ = self.run_plot(root)
            self.assertEqual(code, 2)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_summary(root, "S0", "PASS", 0.95)
            code, _ = self.run_plot(root)
            self.assertEqual(code, 0)

    def test_plot_without_summary_returns_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(plot.main([tmp]), 2)

    def test_legacy_zero_rtf_without_clock_is_invalid_not_fail(self):
        self.assertEqual(plot.row_status({
            "rtf_mean": 0.0, "passed": False, "clock_seen": False,
        }), "INVALID")
        self.assertEqual(plot.row_status({
            "rtf_mean": 0.7, "passed": False, "clock_seen": True,
        }), "FAIL")
        self.assertEqual(plot.row_status({
            "status": "PASS", "valid": True, "passed": True,
            "rtf_mean": None, "clock_seen": True,
        }), "INVALID")
        self.assertEqual(plot.row_status({
            "status": "PASS", "valid": True, "passed": True,
            "rtf_mean": 0.99, "clock_seen": True, "early_terminated": True,
        }), "INVALID")

    def test_batch_exit_code_not_masked_by_old_pass_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_summary(root, "S0", "PASS", 0.95)
            code, _ = self.run_plot(root, ["--batch-exit-code", "2"])
            self.assertEqual(code, 2)
            code, _ = self.run_plot(root, ["--batch-exit-code", "1"])
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
