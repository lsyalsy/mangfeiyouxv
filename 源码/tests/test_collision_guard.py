import ast
import hashlib
import json
import math
import sys
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "ros2_ws" / "src" / "mango_bridge"))

from mango_bridge.collision_guard import (  # noqa: E402
    DEFAULT_PROFILES,
    CollisionConfig,
    CollisionGuard,
    SafetyDecision,
    TreeEnvelope,
    assessment_json,
    decide_action,
    decide_path_action,
    mission_route_points,
)

SCENE = SOURCE / "scene" / "showcase" / "sculta_orchard_trial"
MISSION_PATH = SCENE / "orchard_mission.json"
TREES_PATH = SCENE / "final_trees.csv"
AUDIT_PATH = SOURCE / "results" / "orchard_live" / "evidence" / "orchard_v2_tree_audit.json"
HISTORICAL_MISSION_SHA256 = (
    "6380a9465bd8d67161a14dca8c895093be4231fe729d4743a63ac486cb71f541"
)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_tree(**overrides):
    values = {
        "tree_id": "T1",
        "variant": 3,
        "x": 0.0,
        "y": 0.0,
        "z": 0.0,
        "trunk_radius": 0.2,
        "trunk_top": 2.35,
        "canopy_lower": 1.0,
        "canopy_top": 4.0,
        "canopy_radius": 1.8,
    }
    values.update(overrides)
    return TreeEnvelope(**values)


def guard(*trees, **config):
    return CollisionGuard(list(trees), CollisionConfig(**config))


class GeometryTests(unittest.TestCase):
    def test_trunk_cylinder_side_top_and_inside(self):
        tree = make_tree()
        self.assertEqual(tree.trunk_distance((0, 0, 1)), 0.0)
        self.assertAlmostEqual(tree.trunk_distance((0.7, 0, 1)), 0.5)
        self.assertAlmostEqual(tree.trunk_distance((0, 0, 2.8)), 0.45)
        self.assertAlmostEqual(tree.trunk_distance((0.2, 0, -0.3)), 0.3)

    def test_canopy_capsule_side_and_caps(self):
        tree = make_tree()
        self.assertAlmostEqual(tree.canopy_distance((4.0, 0, 2.0)), 2.2)
        self.assertAlmostEqual(tree.canopy_distance((0, 0, -1.0)), 0.2)
        self.assertAlmostEqual(tree.canopy_distance((0, 0, 6.0)), 0.2)
        self.assertEqual(tree.canopy_distance((0, 0, 2.0)), 0.0)

    def test_csv_transform_is_yaw_independent_and_conservative(self):
        row = {
            "tree_id": "M_TEST", "variant": 3, "x": 10, "y": 20, "z": 1,
            "sx": 2.0, "sy": 1.0, "sz": 2.0, "rotation_z": 0.73,
        }
        tree = TreeEnvelope.from_csv_row(row)
        self.assertEqual(tree.trunk_radius, 0.36)
        self.assertEqual(tree.canopy_radius, 3.6)
        self.assertAlmostEqual(tree.canopy_lower, 1 + 0.907 * 2)
        self.assertAlmostEqual(tree.canopy_top, 1 + 3.8 * 2)
        self.assertAlmostEqual(tree.trunk_top, 1 + 1.257 * 2)

    def test_profiles_match_scene_generator_ast_without_importing_it(self):
        source = (SCENE / "prepare_orchard_details.py").read_text(encoding="utf-8")
        module = ast.parse(source)
        profiles = None
        for node in module.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "PROFILES"
                for target in node.targets
            ):
                profiles = ast.literal_eval(node.value)
        self.assertIsNotNone(profiles)
        normalized = {int(key): value for key, value in profiles.items()}
        self.assertEqual(normalized, DEFAULT_PROFILES)

    def test_grid_index_finds_distant_tree_and_nearest(self):
        distant = make_tree(tree_id="FAR", x=100, y=100)
        collision = guard(distant)
        found, distance, part = collision.nearest((103, 100, 2))
        self.assertEqual(found.tree_id, "FAR")
        self.assertEqual(part, "canopy")
        self.assertAlmostEqual(distance, 1.2)


class PathDetectionTests(unittest.TestCase):
    def test_known_crossing_warns_before_sampled_contact(self):
        assessment = guard(make_tree()).assess_path([
            (-5, 0, 1.5), (5, 0, 1.5)
        ], include_series=False)
        summary = assessment["summary"]
        self.assertGreater(summary["first_safety_alert_s_m"], 0)
        self.assertIsNotNone(summary["first_sampled_contact_s_m"])
        self.assertLess(
            summary["first_safety_alert_s_m"],
            summary["first_sampled_contact_s_m"],
        )
        # Actual canopy+aircraft entry is at s=2.7; warning must precede it.
        self.assertLess(summary["first_safety_alert_s_m"], 2.7)
        self.assertGreater(
            summary["safety_alert_lead_before_sampled_contact_m"], 0
        )
        self.assertGreater(summary["sampled_contact_midpoint_count"], 0)

    def test_lateral_approach_can_warn_without_claiming_contact(self):
        assessment = guard(make_tree()).assess_path([
            (-5, 2.6, 1.5), (5, 2.6, 1.5)
        ], include_series=False)
        summary = assessment["summary"]
        self.assertGreater(summary["safety_alert_child_count"], 0)
        self.assertEqual(summary["sampled_contact_midpoint_count"], 0)
        self.assertEqual(summary["first_sampled_contact_s_m"], None)
        self.assertGreater(summary["minimum_surface_distance_m"], 0.5)

    def test_safe_lateral_paths_have_no_false_alarm(self):
        collision = guard(make_tree())
        for lateral in (3.5, 4.0, 6.0):
            with self.subTest(lateral=lateral):
                result = collision.assess_path(
                    [(-5, lateral, 1.5), (5, lateral, 1.5)],
                    include_series=False,
                )["summary"]
                self.assertEqual(result["safety_alert_child_count"], 0)
                self.assertEqual(result["contact_possible_child_count"], 0)
                self.assertIsNone(result["first_safety_alert_s_m"])

    def test_diagonal_crossing_is_detected(self):
        assessment = guard(make_tree()).assess_path([
            (-5, -5, 1.5), (5, 5, 1.5)
        ], include_series=False)
        summary = assessment["summary"]
        self.assertGreater(summary["sampled_contact_midpoint_count"], 0)
        self.assertIsNotNone(summary["first_safety_alert_s_m"])

    def test_start_and_endpoints_are_covered(self):
        start = guard(make_tree()).assess_path([
            (0, 0, 1.5), (5, 0, 1.5)
        ], include_series=False)["summary"]
        self.assertTrue(start["minimum_tree"]["tree_id"] == "T1")
        self.assertEqual(start["first_sampled_contact_s_m"], 0.0)
        self.assertEqual(start["first_safety_alert_s_m"], 0.0)

        end = guard(make_tree()).assess_path([
            (5, 0, 1.5), (2.3, 0, 1.5)
        ], include_series=False)["summary"]
        self.assertAlmostEqual(end["first_sampled_contact_s_m"], 2.7)
        self.assertEqual(end["first_sampled_contact_s_m"], end["route_length_m"])

    def test_equality_at_aircraft_radius_counts_as_contact(self):
        result = guard(make_tree()).evaluate_position((2.3, 0, 2.0))
        self.assertAlmostEqual(result["surface_distance_m"], 0.5)
        self.assertTrue(result["sampled_contact"])

    def test_high_speed_long_segment_is_subdivided_and_overspeed_reported(self):
        assessment = guard(make_tree(), max_step=0.25).assess_path(
            [(-50, 0, 1.5), (50, 0, 1.5)],
            times_s=[0.0, 10.0],
            include_series=False,
        )
        summary = assessment["summary"]
        self.assertEqual(summary["child_count"], 400)
        self.assertGreater(summary["sampled_contact_midpoint_count"], 0)
        self.assertEqual(summary["timing"]["overspeed_segment_count"], 1)
        self.assertAlmostEqual(summary["timing"]["max_implied_speed_mps"], 10.0)

    def test_small_obstacle_cannot_tunnel_between_sparse_waypoints(self):
        tiny = make_tree(trunk_radius=0.1, canopy_radius=0.2)
        assessment = guard(tiny).assess_path(
            [(-20, 0, 1.5), (20, 0, 1.5)], include_series=False
        )
        self.assertGreater(assessment["summary"]["sampled_contact_midpoint_count"], 0)

    def test_half_step_bound_is_valid_on_a_slanted_child(self):
        collision = guard(make_tree())
        a = (2.0, -1.0, 2.0)
        b = (2.0, 1.0, 2.0)
        length = math.dist(a, b)
        midpoint = ((a[0] + b[0]) / 2, 0.0, 2.0)
        bound = collision.evaluate_position(midpoint, length / 2)
        lower = bound["surface_distance_m"] - length / 2
        for j in range(101):
            t = j / 100
            point = tuple(a[k] + t * (b[k] - a[k]) for k in range(3))
            actual, _ = collision.nearest(point)[1:]
            self.assertGreaterEqual(actual + 1e-8, lower)

    def test_empty_trees_and_invalid_points(self):
        collision = guard()
        result = collision.assess_path([(0, 0, 1), (1, 0, 1)])
        self.assertEqual(result["summary"]["child_count"], 4)
        self.assertIsNone(result["summary"]["minimum_tree"])
        self.assertIsNone(result["summary"]["first_safety_alert_s_m"])
        with self.assertRaises(ValueError):
            collision.assess_path([(0, 0, math.nan), (1, 0, 1)])

    def test_continuous_lower_bound_is_consistent_with_fine_sampling(self):
        collision = guard(make_tree())
        segment = collision.assess_segment((-2, 0.4, 1.5), (2, -0.4, 1.5))
        bound = segment["minimum_continuous_surface_distance_lower_bound_m"]
        fine = []
        for j in range(4001):
            t = j / 4000
            point = (-2 + 4 * t, 0.4 - 0.8 * t, 1.5)
            fine.append(collision.nearest(point)[1])
        self.assertLessEqual(bound, min(fine) + 1e-6)

    def test_tiny_nonzero_segment_uses_true_midpoint_bound(self):
        segment = guard(make_tree()).assess_segment(
            (2.3, 0, 2), (2.3 + 1e-12, 0, 2)
        )
        self.assertAlmostEqual(segment["child_length_m"], 1e-12, places=15)
        self.assertEqual(
            segment["minimum_continuous_surface_distance_lower_bound_m"], 0.5
        )


class DecisionTests(unittest.TestCase):
    def test_braking_distance_is_explicit_assumption(self):
        cfg = CollisionConfig()
        self.assertAlmostEqual(cfg.braking_distance(5.0), 8.0)
        self.assertAlmostEqual(cfg.braking_distance(0.0), 0.0)
        evidence = cfg.to_dict()
        self.assertIn("NOT measured PX4", evidence["braking_model"])

    def test_go_decelerate_hover(self):
        cfg = CollisionConfig()
        self.assertEqual(decide_action(20, 5, cfg).state, "GO")
        slowing = decide_action(8.5, 5, cfg)
        self.assertEqual(slowing.state, "DECELERATE")
        self.assertLess(slowing.speed_limit_mps, 5)
        insufficient_braking = decide_action(4, 5, cfg)
        self.assertEqual(insufficient_braking.state, "HOVER")
        hover = decide_action(0, 5, cfg)
        self.assertEqual(hover.state, "HOVER")
        self.assertEqual(hover.speed_limit_mps, 0)
        self.assertIsInstance(hover, SafetyDecision)

    def test_failsafe_on_stale_invalid_tracker_environment_and_nan(self):
        cfg = CollisionConfig()
        cases = [
            decide_action(20, 5, cfg, data_age_s=0.51),
            decide_action(20, 5, cfg, tracker_healthy=False),
            decide_action(20, 5, cfg, environment_valid=False),
            decide_action(math.nan, 5, cfg),
            decide_action(20, math.nan, cfg),
        ]
        for decision in cases:
            self.assertEqual(decision.state, "FAILSAFE")
            self.assertEqual(decision.speed_limit_mps, 0)
        rtl = decide_action(20, 5, cfg, data_age_s=99, failsafe_mode="rtl")
        self.assertEqual(rtl.action, "failsafe_rtl")

    def test_path_decision_uses_distance_to_first_alert(self):
        collision = guard(make_tree())
        assessment = collision.assess_path(
            [(-5, 0, 1.5), (5, 0, 1.5)], include_series=False
        )
        first = assessment["summary"]["first_safety_alert_s_m"]
        early = decide_path_action(assessment, 0, 5)
        self.assertEqual(early["state"], "HOVER")
        self.assertLess(early["remaining_alert_distance_m"], 8.0)
        early_slow = decide_path_action(assessment, 0, 1.2)
        self.assertEqual(early_slow["state"], "DECELERATE")
        self.assertLess(early_slow["speed_limit_mps"], 1.2)
        at_boundary = decide_path_action(assessment, first, 2)
        self.assertEqual(at_boundary["state"], "HOVER")
        self.assertFalse(at_boundary["mavlink_sent"])

        approaching_slow = decide_path_action(assessment, first - 1.0, 0.2)
        self.assertEqual(approaching_slow["state"], "DECELERATE")
        self.assertLessEqual(approaching_slow["speed_limit_mps"], 0.2)
        invalid_progress = decide_path_action(assessment, 999, 2)
        self.assertEqual(invalid_progress["state"], "FAILSAFE")

        safe = collision.assess_path(
            [(-5, 6, 1.5), (5, 6, 1.5)], include_series=False
        )
        self.assertEqual(decide_path_action(safe, 0, 5)["state"], "GO")

    def test_track_gap_forces_failsafe(self):
        assessment = guard(make_tree()).assess_path(
            [(0, 6, 1.5), (1, 6, 1.5)],
            times_s=[0.0, 2.0],
            include_series=False,
        )
        decision = decide_path_action(assessment, 0, 0.5)
        self.assertEqual(decision["state"], "FAILSAFE")
        self.assertEqual(decision["reason"], "track_time_gap_or_nonpositive_dt")

    def test_audit_serializes_without_nan(self):
        assessment = guard(make_tree()).assess_path(
            [(-5, 0, 1.5), (5, 0, 1.5)], include_series=True
        )
        encoded = assessment_json(assessment)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["schema"], "mango-c1-collision-assessment-v1")
        self.assertTrue(all(
            math.isfinite(point)
            for segment in decoded["segments"]
            for row in segment["distance_series"]
            for point in row["xyz"]
        ))


class MissionAndOrchardTests(unittest.TestCase):
    def test_ned_to_scene_coordinate_conversion(self):
        mission = {
            "home_site": {"x": 10, "y": 20, "z": 3},
            "start_request": {
                "frame": "home_relative_ned",
                "waypoints": [{"x": 5, "y": 7, "relative_z": 12},
                              {"x": 1, "y": 2, "relative_z": 10}],
            },
        }
        points = mission_route_points(mission)
        self.assertEqual(points[0], (17, 25, 15))
        self.assertEqual(points[1], (12, 21, 13))

    def test_scene_pose_adds_v3_tray_home_offset(self):
        import importlib.util
        path = (SOURCE / "ros2_ws" / "src" / "mango_bridge" / "mango_bridge"
                / "orchard_coords.py")
        spec = importlib.util.spec_from_file_location("orchard_coords_v3_test", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        site = {"x": 14.96, "y": -15.15, "z": 0.321289}
        legacy = module.scene_pose((0, 0, 0), (0, 0, 0), site)
        v3 = module.scene_pose((0, 0, 0), (0, 0, 0), site, world_home_z=1.210559)
        self.assertEqual(legacy["scene_y"], 0.0)
        self.assertAlmostEqual(v3["scene_y"], 0.889270, places=5)
        self.assertAlmostEqual(v3["blender_z"], 1.210559, places=5)

    def test_historical_mission_sha_unchanged(self):
        self.assertEqual(sha256(MISSION_PATH), HISTORICAL_MISSION_SHA256)

    @classmethod
    def setUpClass(cls):
        cls.mission = json.loads(MISSION_PATH.read_text(encoding="utf-8"))
        cls.audit = json.loads(AUDIT_PATH.read_text(encoding="utf-8"))
        cls.trees = CollisionGuard.from_csv(TREES_PATH).trees
        cls.assessment = CollisionGuard(cls.trees).assess_path(
            mission_route_points(cls.mission), include_series=False
        )

    def test_real_tree_input_matches_audit(self):
        self.assertEqual(len(self.trees), 4921)
        self.assertEqual(len(self.trees), self.audit["tree_count"])
        self.assertEqual(sha256(TREES_PATH), self.audit["tree_csv_sha256"])

    def test_normal_orchard_main_route_has_no_false_alarm(self):
        summary = self.assessment["summary"]
        self.assertEqual(summary["segment_count"], 6)
        self.assertEqual(summary["child_count"], 660)
        self.assertAlmostEqual(summary["route_length_m"], 164.873799, places=3)
        self.assertEqual(summary["safety_alert_child_count"], 0)
        self.assertEqual(summary["safety_alert_segment_count"], 0)
        self.assertEqual(summary["contact_possible_child_count"], 0)
        self.assertEqual(summary["sampled_contact_midpoint_count"], 0)
        self.assertEqual(
            summary["sampled_contact_endpoint_count_including_shared_endpoints"], 0
        )
        self.assertEqual(summary["preflight_result"], "PASS")
        self.assertGreater(summary["minimum_clearance_after_aircraft_radius_m"], 0)
        self.assertEqual(summary["minimum_tree"]["tree_id"], "M2807")
        self.assertEqual(summary["minimum_tree"]["part"], "canopy")


if __name__ == "__main__":
    unittest.main()
