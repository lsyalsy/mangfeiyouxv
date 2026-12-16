#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""果园平台任务白名单与确认逻辑测试；不访问 WSL/MySQL。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "platform"))

import live_control  # noqa: E402


class OrchardPlatformTest(unittest.TestCase):
    def test_approved_mission_replaces_browser_waypoints(self):
        mission = live_control.orchard_mission()["mission"]
        self.assertIsNotNone(mission)
        body = {
            "action": "start", "mission_id": mission["id"],
            "waypoints": [{"name": "injected", "x": 999, "y": 999, "z": -999}],
            "geofence_radius_m": 9999,
        }
        with patch.object(live_control, "orchard_runtime_active", return_value=True):
            payload = live_control.prepared_start_payload(body)
            live_control.check_confirmation("start", {
                **payload, "safety_ack": "ORCHARD_SYNTHETIC_SITL",
                "confirmation": "CONFIRM_SITL_TAKEOFF",
            })
        self.assertEqual(len(payload["waypoints"]), mission["summary"]["waypoint_count"])
        self.assertNotIn("injected", [w["name"] for w in payload["waypoints"]])
        self.assertEqual(payload["geofence_radius_m"], 70)
        self.assertEqual(payload["max_altitude_m"], 25)

    def test_v2_baseline_is_separate_and_historical_file_unchanged(self):
        old_path = live_control.ORCHARD_MISSION_PATH
        v2_path = live_control.ORCHARD_MISSION_V2_PATH
        old_before = old_path.read_bytes()
        v2 = live_control.orchard_mission("ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE")
        self.assertTrue(v2["available"], v2.get("error"))
        self.assertEqual(v2["mission"]["summary"]["waypoint_count"], 7)
        self.assertFalse(v2["mission"]["baseline"]["four_zone_work_mission"])
        body = {
            "action": "start",
            "mission_id": "ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE",
            "geofence_radius_m": 999,
            "waypoints": [{"name": "injected", "x": 999, "y": 999, "z": 12}],
        }
        payload = live_control.prepared_start_payload(body)
        self.assertEqual(payload["mission_id"], "ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE")
        self.assertEqual(payload["geofence_radius_m"], 70)
        self.assertEqual(len(payload["waypoints"]), 7)
        self.assertNotIn("injected", [w["name"] for w in payload["waypoints"]])
        self.assertEqual(old_path.read_bytes(), old_before)
        self.assertNotEqual(old_path.read_bytes(), v2_path.read_bytes())

    def test_orchard_runtime_rejects_missing_mission_id_even_with_custom_waypoints(self):
        body = {"action": "start", "waypoints": [{"x": 999, "y": 999, "z": 12}]}
        with patch.object(live_control, "orchard_runtime_active", return_value=True):
            with self.assertRaises(live_control.LiveControlError) as caught:
                live_control.prepared_start_payload(body)
        self.assertEqual(caught.exception.status, 400)

        # 即使本地运行标记丢失/过期，也必须查询真实网关身份；不能 fail-open。
        with patch.object(live_control, "orchard_runtime_active", return_value=False), \
             patch.object(live_control, "_run_wsl", return_value={"orchard": {"world_name": "mango_orchard_live"}}):
            with self.assertRaises(live_control.LiveControlError) as caught:
                live_control.prepared_start_payload(body)
        self.assertEqual(caught.exception.status, 400)

        with patch.object(live_control, "orchard_runtime_active", return_value=False), \
             patch.object(live_control, "_run_wsl", side_effect=live_control.LiveControlError("offline", 503)):
            with self.assertRaises(live_control.LiveControlError) as caught:
                live_control.prepared_start_payload(body)
        self.assertEqual(caught.exception.status, 503)

    def test_unknown_or_unvalidated_mission_rejected(self):
        with self.assertRaises(live_control.LiveControlError):
            live_control.prepared_start_payload({"action": "start", "mission_id": "OTHER"})
        with patch.object(live_control, "orchard_mission", return_value={"available": False, "mission": None}):
            with self.assertRaises(live_control.LiveControlError):
                live_control.prepared_start_payload({"action": "start", "mission_id": "ORCHARD_SITE03_ROAD_LOOP_V1"})

    def test_fresh_and_stale_snapshot_never_block_on_wsl(self):
        fresh = {"run_id": "r1", "server_time": 123.0, "connected": True}
        with patch.object(live_control, "read_session", return_value=fresh), \
             patch.object(live_control, "_run_wsl", side_effect=AssertionError("must not probe")):
            result = live_control.status()
        self.assertEqual(result["run_id"], "r1")
        self.assertEqual(result["transport"], "LOCAL_ATOMIC_SESSION")

        stale = {"run_id": "r1", "server_time": 120.0, "cache_stale": True, "cache_age_s": 4.0}
        with patch.object(live_control, "read_session", return_value=stale), \
             patch.object(live_control, "_run_wsl", side_effect=AssertionError("must not block")):
            result = live_control.status()
        self.assertFalse(result["connected"])
        self.assertTrue(result["cached"])
        self.assertTrue(result["cached_status"]["cache_stale"])

    def test_sse_status_marks_frozen_snapshot_stale(self):
        fresh = live_control.sse_status({"connected": True, "status_age_s": 0.4})
        self.assertFalse(fresh["status_stale"])
        frozen = live_control.sse_status({"connected": True, "status_age_s": 4.2})
        self.assertTrue(frozen["status_stale"])
        cached = live_control.sse_status({"connected": True, "cache_stale": True})
        self.assertFalse(cached["connected"])
        self.assertTrue(cached["status_stale"])

    def test_http_status_normalizes_all_freshness_sources(self):
        for raw in (
            {"connected": True, "status_fresh": False},
            {"connected": True, "telemetry_fresh": False},
            {"connected": True, "status_age_s": 9},
            {"connected": True, "status_stale": True},
        ):
            with self.subTest(raw=raw), patch.object(live_control, "read_session", return_value=raw):
                result = live_control.status()
            self.assertTrue(result["status_stale"])

    def test_current_schema_missing_freshness_is_stale(self):
        result = live_control.sse_status({
            "schema": "mango-live-flight-v1", "connected": True,
            "odom_fresh": True, "status_age_s": 0.2,
        })
        self.assertTrue(result["status_stale"])

    def test_approved_orchard_ack_does_not_depend_on_runtime_marker(self):
        body = {
            "_orchard_gateway": True, "confirmation": "CONFIRM_SITL_TAKEOFF",
            "safety_ack": "ORCHARD_SYNTHETIC_SITL",
        }
        with patch.object(live_control, "orchard_runtime_active", return_value=False):
            live_control.check_confirmation("start", body)

    def test_confirmation_mode(self):
        confirm = {"confirmation": "CONFIRM_SITL_TAKEOFF"}
        with patch.object(live_control, "orchard_runtime_active", return_value=False):
            with self.assertRaises(live_control.LiveControlError):
                live_control.check_confirmation("start", {**confirm, "safety_ack": "ORCHARD_SYNTHETIC_SITL"})
            live_control.check_confirmation("start", {**confirm, "safety_ack": "EMPTY_WORLD_SITL"})
        with patch.object(live_control, "orchard_runtime_active", return_value=True):
            with self.assertRaises(live_control.LiveControlError):
                live_control.check_confirmation("start", {**confirm, "safety_ack": "EMPTY_WORLD_SITL"})
            live_control.check_confirmation("start", {**confirm, "safety_ack": "ORCHARD_SYNTHETIC_SITL"})


if __name__ == "__main__":
    unittest.main()
