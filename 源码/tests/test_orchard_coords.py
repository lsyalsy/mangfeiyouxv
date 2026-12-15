#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合成果园坐标与实时状态的纯逻辑测试。"""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "ros2_ws" / "src" / "mango_bridge"))

from mango_bridge.orchard_coords import (  # noqa: E402
    enu_to_three,
    is_stale,
    ned_delta_to_enu,
    normalize_sequence,
    scene_pose,
    three_yaw_from_px4,
)


class OrchardCoordsTest(unittest.TestCase):
    def test_ned_axes_to_three(self):
        home = (100.0, 200.0, -10.0)
        north = (110.0, 200.0, -10.0)
        east = (100.0, 210.0, -10.0)
        above = (100.0, 200.0, -22.0)
        self.assertEqual(ned_delta_to_enu(north, home), (0.0, 10.0, 0.0))
        self.assertEqual(ned_delta_to_enu(east, home), (10.0, 0.0, 0.0))
        self.assertEqual(ned_delta_to_enu(above, home), (0.0, 0.0, 12.0))
        self.assertEqual(enu_to_three(10, 20, 12), (10, 12, -20))

    def test_scene_pose_uses_committed_home_not_world_origin(self):
        site = {"x": 14.960386, "y": -15.149575, "z": 0.321289}
        home_ned = (36.9, -40.7, -0.32)
        current = (46.9, -30.7, -12.32)
        pose = scene_pose(current, home_ned, site, math.pi / 2)
        self.assertAlmostEqual(pose["east_m"], 10.0)
        self.assertAlmostEqual(pose["north_m"], 10.0)
        self.assertAlmostEqual(pose["up_m"], 12.0)
        self.assertAlmostEqual(pose["scene_x"], 10.0)
        self.assertAlmostEqual(pose["scene_y"], 12.0)
        self.assertAlmostEqual(pose["scene_z"], -10.0)
        self.assertAlmostEqual(pose["blender_x"], site["x"] + 10)
        self.assertAlmostEqual(pose["blender_y"], site["y"] + 10)
        self.assertAlmostEqual(pose["blender_z"], site["z"] + 12)
        self.assertAlmostEqual(pose["scene_y_rad"], -math.pi / 2)

    def test_round_trip_local_world(self):
        site = {"x": 14.96, "y": -15.15, "z": 0.32}
        for north, east, up in [(0, 0, 0), (10, 0, 8), (0, 10, 12), (-25, 48, 12)]:
            pose = scene_pose((north, east, -up), (0, 0, 0), site)
            self.assertAlmostEqual(pose["blender_x"] - site["x"], east, places=9)
            self.assertAlmostEqual(pose["blender_y"] - site["y"], north, places=9)
            self.assertAlmostEqual(pose["blender_z"] - site["z"], up, places=9)

    def test_sequence_and_stale(self):
        self.assertEqual(normalize_sequence(12), 12)
        self.assertEqual(normalize_sequence("13"), 13)
        self.assertEqual(normalize_sequence(-1), -1)
        self.assertEqual(normalize_sequence(True), -1)
        self.assertEqual(normalize_sequence(None), -1)
        self.assertTrue(is_stale({"status_age_s": 3.01}, 100))
        self.assertFalse(is_stale({"status_age_s": 2.99}, 100))
        self.assertTrue(is_stale({"server_time": 90}, 100, 3))
        self.assertFalse(is_stale({"server_time": 98}, 100, 3))
        self.assertTrue(is_stale({}, 100))

    def test_yaw_is_not_mirrored(self):
        self.assertEqual(three_yaw_from_px4(0), 0)
        self.assertAlmostEqual(three_yaw_from_px4(math.pi / 2), -math.pi / 2)


if __name__ == "__main__":
    unittest.main()
