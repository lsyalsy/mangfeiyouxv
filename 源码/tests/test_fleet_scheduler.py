#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C3 最小调度器离线测试；不宣称两机 SITL 或全局最优。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest

SOURCE = Path(__file__).resolve().parents[1]
PACKAGE = SOURCE / "ros2_ws" / "src" / "mango_bridge" / "mango_bridge"
pkg = types.ModuleType("mango_bridge")
pkg.__path__ = [str(PACKAGE)]
sys.modules.setdefault("mango_bridge", pkg)
spec = importlib.util.spec_from_file_location("mango_bridge.fleet_scheduler",
                                               PACKAGE / "fleet_scheduler.py")
scheduler = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = scheduler
spec.loader.exec_module(scheduler)


class SchedulerTests(unittest.TestCase):
    def test_claim_is_idempotent_and_prefers_zone(self):
        tasks = [scheduler.MissionTask("task-z1", "Z1", ((0, 0, -10), (10, 0, -10))),
                 scheduler.MissionTask("task-z2", "Z2", ((0, 0, -10), (0, 10, -10)))]
        drones = [{"drone_id": "uav_v2_01", "zone_id": "Z1"},
                  {"drone_id": "uav_v2_03", "zone_id": "Z2"}]
        first, decisions = scheduler.claim_tasks(tasks, drones, now=100)
        self.assertEqual({row["task_id"]: row["drone_id"] for row in first},
                         {"task-z1": "uav_v2_01", "task-z2": "uav_v2_03"})
        second, replay = scheduler.claim_tasks(tasks, drones, existing_claims=first, now=101)
        self.assertEqual(len(second), 2)
        self.assertTrue(all(row["decision"] == "DEDUPLICATED" for row in replay))

    def test_crossing_routes_detected_and_layered(self):
        routes = [
            {"drone_id": "uav_v2_01", "task_id": "a",
             "points": ((-20, 0, -10), (20, 0, -10))},
            {"drone_id": "uav_v2_03", "task_id": "b",
             "points": ((0, -20, -10), (0, 20, -10))},
        ]
        conflicts = scheduler.detect_route_conflicts(routes, min_separation_m=3)
        self.assertEqual(len(conflicts), 1)
        self.assertLess(conflicts[0]["min_horizontal_m"], 0.01)
        assignments = [{"drone_id": "uav_v2_01", "altitude_layer": 0},
                       {"drone_id": "uav_v2_03", "altitude_layer": 1}]
        decisions = scheduler.resolve_conflicts(conflicts, assignments)
        self.assertEqual(decisions[0]["action"], "CHANGE_LAYER_OR_WAIT")
        self.assertEqual(decisions[0]["drone_id"], "uav_v2_03")
        self.assertEqual(decisions[0]["execution"], "NOT_SENT")

    def test_vertical_separation_suppresses_conflict(self):
        routes = [
            {"drone_id": "a", "points": ((-10, 0, -10), (10, 0, -10))},
            {"drone_id": "b", "points": ((0, -10, -20), (0, 10, -20))},
        ]
        self.assertEqual(scheduler.detect_route_conflicts(routes), [])

    def test_default_min_separation_matches_five_meter_metric(self):
        # 文档口径“最小间隔 ≥5 m”：默认 4 m 平行间隔应报冲突，5 m 不报。
        def parallel(offset):
            return [
                {"drone_id": "a", "points": ((-10, 0, -10), (10, 0, -10))},
                {"drone_id": "b", "points": ((-10, offset, -10), (10, offset, -10))},
            ]
        conflicts = scheduler.detect_route_conflicts(parallel(4.0))
        self.assertEqual(len(conflicts), 1)
        self.assertAlmostEqual(conflicts[0]["min_horizontal_m"], 4.0, places=3)
        self.assertEqual(scheduler.detect_route_conflicts(parallel(5.0)), [])

    def test_no_duplicate_drone_assignment_and_queue_when_empty(self):
        tasks = [scheduler.MissionTask(f"t{i}", "Z1", ((0, 0, -8), (1, 1, -8)))
                 for i in range(3)]
        assignments, decisions = scheduler.claim_tasks(
            tasks, [{"drone_id": "uav_v2_01", "zone_id": "Z1"}], now=1)
        self.assertEqual(len(assignments), 1)
        self.assertEqual(sum(d["decision"] == "QUEUED" for d in decisions), 2)

    def test_audit_is_json_serializable(self):
        assignments, _ = scheduler.claim_tasks(
            [scheduler.MissionTask("t1", "Z1", ((0, 0, -8), (1, 0, -8)))],
            [{"drone_id": "uav_v2_01", "zone_id": "Z1"}], now=1)
        text = json.dumps(assignments, ensure_ascii=False, allow_nan=False)
        self.assertIn("uav_v2_01", text)


if __name__ == "__main__":
    unittest.main()
