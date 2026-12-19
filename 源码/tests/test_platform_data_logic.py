#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台展示数值口径回归：派生基线 CSV、证据汇总与 live 场景计数。"""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
import sys
import unittest

SOURCE_DIR = Path(__file__).resolve().parents[1]
RESULTS_DIR = SOURCE_DIR / "results"
BENCHMARK_DIR = RESULTS_DIR / "sitl_benchmark"
LIVE_ASSET_DIR = SOURCE_DIR / "platform" / "public" / "live-orchard"

_spec = importlib.util.spec_from_file_location(
    "mango_platform_server_data_logic", SOURCE_DIR / "platform" / "server.py"
)
server = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = server
_spec.loader.exec_module(server)

EXPECTED_COLUMNS = [
    "tier", "status", "rtf_mean", "rtf_p10", "rtf_min", "duration_s",
    "elapsed_s", "measured_samples", "cpu_mean_pct", "mem_peak_mb", "scope",
    "arm_requests_sent_by_driver", "arming_state_evidence",
]
MISSING_FIELDS = ["rtf_min", "cpu_mean_pct", "mem_peak_mb"]
COMPARED_FIELDS = [
    "status", "rtf_mean", "rtf_p10", "duration_s", "elapsed_s",
    "measured_samples", "scope", "arm_requests_sent_by_driver",
    "arming_state_evidence",
]


def load_midterm_benchmark():
    data = json.loads((RESULTS_DIR / "midterm_offline_status.json").read_text(encoding="utf-8"))
    return data, data["runtime_evidence"]["benchmark"]


class BenchmarkDerivationTests(unittest.TestCase):
    def test_csv_columns_and_values_match_midterm_json(self):
        _, source = load_midterm_benchmark()
        csv_path = BENCHMARK_DIR / "summary_table.csv"
        self.assertTrue(csv_path.is_file())
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(reader.fieldnames, EXPECTED_COLUMNS)
            rows = list(reader)
        self.assertEqual([row["tier"] for row in rows], ["S0", "S1", "S2"])
        for row in rows:
            expected = source[row["tier"]]
            for key in COMPARED_FIELDS:
                if key in {"rtf_mean", "rtf_p10", "duration_s", "elapsed_s"}:
                    self.assertAlmostEqual(float(row[key]), float(expected[key]), places=9)
                elif key == "measured_samples":
                    self.assertEqual(int(row[key]), expected[key])
                elif key == "arm_requests_sent_by_driver":
                    self.assertEqual(row[key], str(expected[key]).lower())
                else:
                    self.assertEqual(row[key], expected[key])
            for key in MISSING_FIELDS:
                self.assertEqual(row[key], "", f"{key} 缺失字段必须留空，不得补值")

    def test_load_benchmark_reads_csv_not_fallback(self):
        _, source = load_midterm_benchmark()
        rows = server.load_benchmark()
        self.assertEqual([row["tier"] for row in rows], ["S0", "S1", "S2"])
        for row in rows:
            expected = source[row["tier"]]
            for key in COMPARED_FIELDS:
                self.assertEqual(row[key], expected[key], f"{row['tier']}.{key}")
            for key in MISSING_FIELDS:
                self.assertIsNone(row[key])
        meta = server.benchmark_meta()
        self.assertFalse(meta["degraded"])
        self.assertTrue(meta["derived"])
        self.assertEqual(meta["source"], "源码/results/sitl_benchmark/summary_table.csv")
        self.assertEqual(meta["derivation_note"], "源码/results/sitl_benchmark/README.md")
        self.assertEqual(meta["missing_fields"], MISSING_FIELDS)

    def test_derivation_note_documents_source_mapping_and_missing_fields(self):
        note = (BENCHMARK_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("midterm_offline_status.json", note)
        self.assertIn("runtime_evidence.benchmark", note)
        for column in EXPECTED_COLUMNS:
            self.assertIn(column, note)
        for field in MISSING_FIELDS:
            self.assertIn(field, note)
        self.assertIn("留空", note)


class EvidenceAndSceneSummaryTests(unittest.TestCase):
    def test_evidence_summary_reads_midterm_values(self):
        midterm, _ = load_midterm_benchmark()
        handoff = json.loads((RESULTS_DIR / "wsl_runtime_handoff.json").read_text(encoding="utf-8"))
        manifest = server.load_manifest()
        summary = server.evidence_summary(handoff, midterm, manifest, server.load_benchmark())
        self.assertEqual(summary["unit_tests"]["count"], 196)
        self.assertTrue(summary["unit_tests"]["passed"])
        self.assertEqual(summary["unit_tests"]["source"],
                         "源码/results/midterm_offline_status.json#unit_tests")
        self.assertEqual((summary["stage1"]["pass"], summary["stage1"]["fail"],
                          summary["stage1"]["warn"]), (15, 0, 0))
        self.assertEqual(summary["events"]["groups"], 30)
        self.assertEqual(summary["events"]["total"], 3676)
        self.assertEqual(summary["benchmark"]["tiers"], 3)

    def test_live_orchard_summary_matches_asset_files(self):
        trees = json.loads((LIVE_ASSET_DIR / "tree_instances.json").read_text(encoding="utf-8"))
        layout = json.loads((LIVE_ASSET_DIR / "drone_layout_v3.json").read_text(encoding="utf-8"))
        mission = json.loads((SOURCE_DIR / "scene" / "showcase" / "sculta_orchard_trial"
                              / "orchard_mission.json").read_text(encoding="utf-8"))
        summary = server.live_orchard_summary()
        self.assertEqual(summary["tree_count"], len(trees))
        self.assertEqual(summary["tree_count"], 4921)
        self.assertEqual(summary["zones"], len(layout["zones"]))
        self.assertEqual(summary["zones"], 4)
        self.assertEqual(summary["pads"], sum(len(z["pads"]) for z in layout["zones"]))
        self.assertEqual(summary["pads"], 8)
        self.assertEqual(summary["drones"], len(layout["drones"]))
        self.assertEqual(summary["drones"], 8)
        self.assertEqual(summary["waypoints"], len(mission["waypoints_local"]))
        self.assertEqual(summary["waypoints"], 7)

    def test_historical_devices_follow_midterm_multi_instances(self):
        midterm, _ = load_midterm_benchmark()
        expected = midterm["runtime_evidence"]["multi"]["instances"]
        devices = server.historical_devices()
        self.assertEqual(len(devices), expected)
        self.assertEqual(len(devices), 3)
        self.assertTrue(all(d["origin"] == "HISTORICAL_SITL" for d in devices))


if __name__ == "__main__":
    unittest.main()
