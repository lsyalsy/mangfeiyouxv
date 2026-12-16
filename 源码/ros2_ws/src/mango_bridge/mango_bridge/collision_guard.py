"""Offline-friendly continuous-conservative tree collision guard.

The module deliberately depends only on the Python standard library.  It does
not import rclpy, send MAVLink commands, arm, take off, or choose a detour.

Geometry and coordinate conventions
-----------------------------------
Input positions are metric, right-handed world coordinates ``(x, y, z)`` with
``+z`` up.  For the SITE_03 Blender/Gazebo trees, ``z`` is the visual instance
origin from ``final_trees.csv`` (not ``ground_z``).  A home-relative NED mission
must be converted by :func:`mission_route_points` first.

Each tree is bounded by:

* a vertical cylinder for the tapered trunk (its largest radius is used);
* a vertical capsule for the canopy (a line segment with spherical end caps).

``max(sx, sy)`` and ``sz`` make the bounds independent of yaw and of the actual
elliptical footprint.  The bounds are intentionally conservative, not a mesh
exact distance or a claim about the real foliage surface.

Continuous guarantee for a straight child segment
-------------------------------------------------
Distance to a closed solid is 1-Lipschitz.  If a child has length ``L`` and its
midpoint is ``m``, every point ``p`` on that child satisfies
``d(p) >= d(m) - L/2``.  Thus ``d(m) - L/2`` is a valid lower bound for the
whole child, including its endpoints.  Children are at most ``max_step`` long.
This can flag a conservative possibility; it is not evidence of an actual
collision between samples.
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

Vec3 = Tuple[float, float, float]
EPS = 1e-9

# Copied from scene/showcase/sculta_orchard_trial/prepare_orchard_details.py
# (2026-12-15).  Tests check this against the generator when available.
DEFAULT_PROFILES: Dict[int, Dict[str, float]] = {
    1: {"lower": 0.672, "top": 3.000, "radius": 1.80},
    2: {"lower": 1.000, "top": 3.400, "radius": 1.80},
    3: {"lower": 0.907, "top": 3.800, "radius": 1.80},
    4: {"lower": 0.817, "top": 4.100, "radius": 1.80},
    5: {"lower": 0.950, "top": 4.400, "radius": 1.80},
}
TRUNK_BOTTOM_RADIUS = 0.18
TRUNK_MAX_LOCAL_TOP = 2.35
TRUNK_LOWER_EXTRA = 0.35


def _finite_point(point: Sequence[float], name: str = "point") -> Vec3:
    if len(point) != 3:
        raise ValueError(f"{name} must contain x,y,z")
    result = (float(point[0]), float(point[1]), float(point[2]))
    if not all(math.isfinite(value) for value in result):
        raise ValueError(f"{name} contains a non-finite coordinate")
    return result


def _rounded(value: Optional[float], digits: int = 6) -> Optional[float]:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def _distance(a: Vec3, b: Vec3) -> float:
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3)))


@dataclass(frozen=True)
class CollisionConfig:
    """All distances are metres and all speeds are metres/second."""

    aircraft_radius: float = 0.5
    safety_margin: float = 1.0
    max_speed: float = 5.0
    approach_speed: float = 1.0
    brake_deceleration: float = 2.0
    reaction_time_s: float = 0.35
    approach_buffer_m: float = 1.0
    max_step: float = 0.25
    max_data_age_s: float = 0.5
    max_track_gap_s: float = 0.5

    def __post_init__(self) -> None:
        nonnegative = ("aircraft_radius", "safety_margin", "reaction_time_s",
                       "approach_buffer_m", "max_data_age_s", "max_track_gap_s")
        positive = ("max_speed", "approach_speed", "brake_deceleration", "max_step")
        for name in nonnegative + positive:
            value = float(getattr(self, name))
            object.__setattr__(self, name, value)
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
            if name in nonnegative and value < 0.0:
                raise ValueError(f"{name} must be >= 0")
            if name in positive and value <= 0.0:
                raise ValueError(f"{name} must be > 0")

    def braking_distance(self, speed_mps: float) -> float:
        """Reaction travel plus constant-deceleration travel (not calibrated)."""
        speed = float(speed_mps)
        if not math.isfinite(speed) or speed < 0.0:
            return math.inf
        return self.reaction_time_s * speed + speed * speed / (
            2.0 * self.brake_deceleration
        )

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload["braking_distance_at_max_speed_m"] = self.braking_distance(
            self.max_speed
        )
        payload["max_step_time_equivalent_at_max_speed_s"] = (
            self.max_step / self.max_speed
        )
        payload["braking_model"] = (
            "reaction_time*speed + speed^2/(2*brake_deceleration); "
            "explicit offline assumption, NOT measured PX4 braking performance"
        )
        payload["continuous_bound"] = (
            "child midpoint surface distance minus child_length/2; "
            "subtract aircraft_radius and safety_margin for net clearance"
        )
        return payload


@dataclass(frozen=True)
class TreeEnvelope:
    tree_id: str
    variant: int
    x: float
    y: float
    z: float
    trunk_radius: float
    trunk_top: float
    canopy_lower: float
    canopy_top: float
    canopy_radius: float

    def __post_init__(self) -> None:
        values = (self.x, self.y, self.z, self.trunk_radius, self.trunk_top,
                  self.canopy_lower, self.canopy_top, self.canopy_radius)
        if not all(math.isfinite(value) for value in values):
            raise ValueError(f"{self.tree_id}: non-finite tree envelope")
        if min(self.trunk_radius, self.canopy_radius) < 0.0:
            raise ValueError(f"{self.tree_id}: negative radius")
        if self.trunk_top < self.z or self.canopy_top < self.canopy_lower:
            raise ValueError(f"{self.tree_id}: invalid vertical envelope")

    @property
    def bound_radius(self) -> float:
        return max(self.trunk_radius, self.canopy_radius)

    @property
    def zmin(self) -> float:
        return self.z

    @property
    def zmax(self) -> float:
        return max(self.trunk_top, self.canopy_top + self.canopy_radius)

    @classmethod
    def from_csv_row(
        cls,
        row: Mapping[str, Any],
        profiles: Mapping[int, Mapping[str, float]] = DEFAULT_PROFILES,
    ) -> "TreeEnvelope":
        tree_id = str(row["tree_id"])
        variant = int(row["variant"])
        if variant not in profiles:
            raise ValueError(f"{tree_id}: unsupported variant {variant}")
        profile = profiles[variant]
        x, y, z = (float(row[key]) for key in ("x", "y", "z"))
        sx, sy, sz = (float(row[key]) for key in ("sx", "sy", "sz"))
        if min(sx, sy, sz) <= 0.0:
            raise ValueError(f"{tree_id}: scale factors must be positive")
        radial_scale = max(sx, sy)
        trunk_top_local = min(
            TRUNK_MAX_LOCAL_TOP,
            float(profile["lower"]) + TRUNK_LOWER_EXTRA,
        )
        return cls(
            tree_id=tree_id,
            variant=variant,
            x=x,
            y=y,
            z=z,
            trunk_radius=TRUNK_BOTTOM_RADIUS * radial_scale,
            trunk_top=z + trunk_top_local * sz,
            canopy_lower=z + float(profile["lower"]) * sz,
            canopy_top=z + float(profile["top"]) * sz,
            canopy_radius=float(profile["radius"]) * radial_scale,
        )

    def horizontal_lower_bound(self, point: Vec3) -> float:
        return max(0.0, math.hypot(point[0] - self.x, point[1] - self.y)
                   - self.bound_radius)

    def trunk_distance(self, point: Vec3) -> float:
        """Distance to the closed, finite vertical cylinder; zero inside."""
        radial = math.hypot(point[0] - self.x, point[1] - self.y)
        outside_radial = max(0.0, radial - self.trunk_radius)
        outside_z = max(self.z - point[2], 0.0, point[2] - self.trunk_top)
        return math.hypot(outside_radial, outside_z)

    def canopy_distance(self, point: Vec3) -> float:
        """Distance to the closed vertical capsule; zero inside."""
        radial = math.hypot(point[0] - self.x, point[1] - self.y)
        if point[2] < self.canopy_lower:
            axial = self.canopy_lower - point[2]
        elif point[2] > self.canopy_top:
            axial = point[2] - self.canopy_top
        else:
            axial = 0.0
        centerline_distance = math.hypot(radial, axial)
        return max(0.0, centerline_distance - self.canopy_radius)

    def surface_distance(self, point: Vec3) -> Tuple[float, str]:
        trunk = self.trunk_distance(point)
        canopy = self.canopy_distance(point)
        if trunk <= canopy:
            return trunk, "trunk"
        return canopy, "canopy"

    def identity(self) -> Dict[str, Any]:
        return {"tree_id": self.tree_id, "variant": self.variant}


def load_trees_csv(
    path: Path,
    profiles: Mapping[int, Mapping[str, float]] = DEFAULT_PROFILES,
) -> List[TreeEnvelope]:
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    required = {"tree_id", "variant", "x", "y", "z", "sx", "sy", "sz"}
    if not rows or not required.issubset(rows[0]):
        missing = sorted(required - set(rows[0] if rows else {}))
        raise ValueError(f"tree CSV missing columns: {missing}")
    trees = [TreeEnvelope.from_csv_row(row, profiles) for row in rows]
    if len({tree.tree_id for tree in trees}) != len(trees):
        raise ValueError("tree_id must be unique")
    return trees


class CollisionGuard:
    """Tree index plus path assessment; no I/O beyond optional tree loading."""

    def __init__(
        self,
        trees: Iterable[TreeEnvelope],
        config: Optional[CollisionConfig] = None,
        *,
        grid_cell_size: float = 16.0,
    ) -> None:
        self.trees = list(trees)
        self.config = config or CollisionConfig()
        if grid_cell_size <= 0.0:
            raise ValueError("grid_cell_size must be positive")
        self.grid_cell_size = float(grid_cell_size)
        self.max_bound = max((tree.bound_radius for tree in self.trees), default=0.0)
        self.grid: Dict[Tuple[int, int], List[TreeEnvelope]] = {}
        for tree in self.trees:
            key = self._cell(tree.x, tree.y)
            self.grid.setdefault(key, []).append(tree)

    @classmethod
    def from_csv(
        cls,
        path: Path,
        config: Optional[CollisionConfig] = None,
        profiles: Mapping[int, Mapping[str, float]] = DEFAULT_PROFILES,
    ) -> "CollisionGuard":
        return cls(load_trees_csv(path, profiles), config)

    def _cell(self, x: float, y: float) -> Tuple[int, int]:
        size = self.grid_cell_size
        return math.floor(x / size), math.floor(y / size)

    def candidates(self, point: Vec3, search_radius: float) -> Iterable[TreeEnvelope]:
        """Return trees whose horizontal lower bound may be <= search_radius."""
        if search_radius < 0.0 or not math.isfinite(search_radius):
            raise ValueError("search_radius must be finite and >= 0")
        span = search_radius + self.max_bound
        min_cx, min_cy = self._cell(point[0] - span, point[1] - span)
        max_cx, max_cy = self._cell(point[0] + span, point[1] + span)
        found: List[TreeEnvelope] = []
        for cx in range(min_cx, max_cx + 1):
            for cy in range(min_cy, max_cy + 1):
                found.extend(self.grid.get((cx, cy), ()))
        return found

    def nearest(self, point: Vec3) -> Tuple[Optional[TreeEnvelope], float, str]:
        """Exact nearest envelope distance, using an expanding grid search."""
        if not self.trees:
            return None, math.inf, "none"
        radius = max(1.0, self.grid_cell_size)
        best_tree: Optional[TreeEnvelope] = None
        best_distance = math.inf
        best_part = "none"
        while True:
            for tree in self.candidates(point, radius):
                # A valid lower bound lets us skip expensive shape evaluation.
                if tree.horizontal_lower_bound(point) > best_distance:
                    continue
                distance, part = tree.surface_distance(point)
                if distance < best_distance:
                    best_tree, best_distance, best_part = tree, distance, part
            # Every unvisited tree has horizontal lower bound > radius.
            if best_distance <= radius or radius > 1.0e12:
                return best_tree, best_distance, best_part
            radius *= 2.0

    def evaluate_position(self, point: Sequence[float], half_step: float = 0.0) -> Dict[str, Any]:
        point = _finite_point(point)
        if half_step < 0.0 or not math.isfinite(half_step):
            raise ValueError("half_step must be finite and >= 0")
        tree, distance, part = self.nearest(point)
        radius = self.config.aircraft_radius
        margin = self.config.safety_margin
        violations = []
        if self.trees:
            threshold = radius + margin + half_step
            for candidate in self.candidates(point, threshold):
                if candidate.horizontal_lower_bound(point) > threshold:
                    continue
                candidate_distance, candidate_part = candidate.surface_distance(point)
                if candidate_distance - half_step <= radius + margin + EPS:
                    violations.append({
                        **candidate.identity(),
                        "part": candidate_part,
                        "surface_distance_m": candidate_distance,
                        "conservative_surface_lower_bound_m": max(
                            0.0, candidate_distance - half_step
                        ),
                        "net_clearance_lower_bound_m": (
                            candidate_distance - half_step - radius - margin
                        ),
                    })
        return {
            "xyz": point,
            "nearest_tree": tree,
            "nearest_part": part,
            "surface_distance_m": distance,
            "half_step_m": half_step,
            "net_clearance_lower_bound_m": (
                distance - half_step - radius - margin
                if math.isfinite(distance) else math.inf
            ),
            "sampled_contact": distance <= radius + EPS,
            "contact_possible": distance - half_step <= radius + EPS,
            "safety_envelope_possible": (
                distance - half_step <= radius + margin + EPS
            ),
            "violations": violations,
        }

    @staticmethod
    def _nearest_payload(result: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        tree = result["nearest_tree"]
        if tree is None:
            return None
        return {
            **tree.identity(),
            "part": result["nearest_part"],
            "surface_distance_m": _rounded(result["surface_distance_m"]),
            "net_clearance_lower_bound_m": _rounded(
                result["net_clearance_lower_bound_m"]
            ),
        }

    def assess_segment(
        self,
        start: Sequence[float],
        end: Sequence[float],
        index: int = 0,
        start_s: float = 0.0,
        *,
        include_series: bool = True,
    ) -> Dict[str, Any]:
        a, b = _finite_point(start, "segment start"), _finite_point(end, "segment end")
        length = _distance(a, b)
        if length == 0.0:
            count = 1
            child_length = 0.0
        else:
            count = max(1, math.ceil(length / self.config.max_step))
            child_length = length / count
        half = child_length / 2.0

        start_result = self.evaluate_position(a)
        end_result = self.evaluate_position(b)
        minimum = self._minimum_result(start_result, end_result)
        minimum_surface_lower_bound = min(
            start_result["surface_distance_m"], end_result["surface_distance_m"]
        )
        first_contact_s = start_s if start_result["sampled_contact"] else None
        first_safety_s = None
        first_contact_possible_s = None
        first_alert = None
        contact_child_count = 0
        safety_child_count = 0
        contact_possible_child_count = 0
        series: List[Dict[str, Any]] = []

        for j in range(count):
            fraction = (j + 0.5) / count if length > 0.0 else 0.0
            midpoint = tuple(a[k] + (b[k] - a[k]) * fraction for k in range(3))
            result = self.evaluate_position(midpoint, half)
            route_s = start_s + j * child_length
            sample_s = start_s + (j + 0.5) * child_length
            if result["surface_distance_m"] < minimum["surface_distance_m"]:
                minimum = result
            minimum_surface_lower_bound = min(
                minimum_surface_lower_bound,
                result["surface_distance_m"] - half,
            )
            if result["safety_envelope_possible"]:
                safety_child_count += 1
                if first_safety_s is None:
                    # The whole upcoming child is checked before traversal, so
                    # its start is the earliest conservative alert position.
                    first_safety_s = route_s
                    first_alert = {
                        "route_s_m": _rounded(route_s),
                        "sample_s_m": _rounded(sample_s),
                        "child_index": j,
                        "t0": _rounded(j / count if length > 0.0 else 0.0, 9),
                        "midpoint_xyz": [_rounded(v) for v in midpoint],
                        **self._nearest_payload(result),
                    }
            if result["contact_possible"]:
                contact_possible_child_count += 1
                if first_contact_possible_s is None:
                    first_contact_possible_s = route_s
            if result["sampled_contact"]:
                contact_child_count += 1
                if first_contact_s is None:
                    first_contact_s = sample_s
            if include_series:
                nearest = result["nearest_tree"]
                series.append({
                    "route_s_m": _rounded(sample_s),
                    "xyz": [_rounded(v) for v in midpoint],
                    "surface_distance_m": _rounded(result["surface_distance_m"]),
                    "conservative_net_clearance_m": _rounded(
                        result["net_clearance_lower_bound_m"]
                    ),
                    "tree_id": None if nearest is None else nearest.tree_id,
                    "part": result["nearest_part"],
                })

        if end_result["sampled_contact"] and first_contact_s is None:
            first_contact_s = start_s + length
        if end_result["surface_distance_m"] < minimum["surface_distance_m"]:
            minimum = end_result
        minimum_surface_lower_bound = min(
            minimum_surface_lower_bound, end_result["surface_distance_m"]
        )

        return {
            "index": index,
            "start_xyz": list(a),
            "end_xyz": list(b),
            "length_m": length,
            "child_count": count,
            "child_length_m": child_length,
            "half_child_length_m": half,
            "safety_alert_child_count": safety_child_count,
            "contact_possible_child_count": contact_possible_child_count,
            "sampled_contact_midpoint_count": contact_child_count,
            "start_sampled_contact": start_result["sampled_contact"],
            "end_sampled_contact": end_result["sampled_contact"],
            "first_safety_alert_s_m": first_safety_s,
            "first_contact_possible_s_m": first_contact_possible_s,
            "first_sampled_contact_s_m": first_contact_s,
            "first_alert": first_alert,
            "minimum": self._nearest_payload(minimum),
            "minimum_continuous_surface_distance_lower_bound_m": _rounded(
                minimum_surface_lower_bound
            ),
            "distance_series": series,
        }

    @staticmethod
    def _minimum_result(a: Mapping[str, Any], b: Mapping[str, Any]) -> Mapping[str, Any]:
        if a["surface_distance_m"] <= b["surface_distance_m"]:
            return a
        return b

    def assess_path(
        self,
        points: Sequence[Sequence[float]],
        *,
        times_s: Optional[Sequence[float]] = None,
        include_series: bool = True,
        segment_prefix: str = "segment",
    ) -> Dict[str, Any]:
        if len(points) < 2:
            raise ValueError("a path needs at least two points")
        converted = [_finite_point(point, f"path point {i}")
                      for i, point in enumerate(points)]
        if times_s is not None and len(times_s) != len(converted):
            raise ValueError("times_s must have the same length as points")

        timing_faults: List[str] = []
        gaps = 0
        overspeed = 0
        max_implied_speed = 0.0
        if times_s is not None:
            times = [float(value) for value in times_s]
            if not all(math.isfinite(value) for value in times):
                raise ValueError("times_s contains a non-finite value")
            for i, dt in enumerate(b - a for a, b in zip(times, times[1:])):
                length = _distance(converted[i], converted[i + 1])
                if dt <= 0.0:
                    timing_faults.append(f"nonpositive_dt_at_{i}")
                    continue
                speed = length / dt
                max_implied_speed = max(max_implied_speed, speed)
                if dt > self.config.max_track_gap_s:
                    gaps += 1
                if speed > self.config.max_speed + EPS:
                    overspeed += 1

        segments = []
        route_s = 0.0
        total_length = 0.0
        for i, (a, b) in enumerate(zip(converted, converted[1:])):
            segment = self.assess_segment(
                a, b, i, route_s, include_series=include_series
            )
            segments.append(segment)
            route_s += segment["length_m"]
            total_length += segment["length_m"]

        def first_route_value(key: str) -> Optional[float]:
            values = [segment[key] for segment in segments
                      if segment[key] is not None]
            return min(values) if values else None

        first_safety = first_route_value("first_safety_alert_s_m")
        first_contact = first_route_value("first_sampled_contact_s_m")
        first_possible = first_route_value("first_contact_possible_s_m")
        minimum = min((segment["minimum"] for segment in segments
                       if segment["minimum"] is not None),
                      key=lambda item: item["surface_distance_m"], default=None)
        continuous_lower = min(
            segment["minimum_continuous_surface_distance_lower_bound_m"]
            for segment in segments
            if segment["minimum_continuous_surface_distance_lower_bound_m"] is not None
        ) if any(segment["minimum"] is not None for segment in segments) else None
        total_children = sum(segment["child_count"] for segment in segments)
        alert_children = sum(segment["safety_alert_child_count"]
                             for segment in segments)
        alert_segments = sum(segment["safety_alert_child_count"] > 0
                             for segment in segments)
        contact_possible_children = sum(
            segment["contact_possible_child_count"] for segment in segments
        )
        endpoint_contacts = sum(
            int(segment["start_sampled_contact"]) + int(segment["end_sampled_contact"])
            for segment in segments
        )
        failsafe_required = bool(timing_faults or gaps)
        summary = {
            "segment_prefix": segment_prefix,
            "point_count": len(converted),
            "segment_count": len(segments),
            "route_length_m": _rounded(total_length),
            "child_count": total_children,
            "safety_alert_child_count": alert_children,
            "safety_alert_segment_count": alert_segments,
            "safety_alert_child_rate": (
                alert_children / total_children if total_children else 0.0
            ),
            "safety_alert_segment_rate": alert_segments / len(segments),
            "contact_possible_child_count": contact_possible_children,
            "sampled_contact_midpoint_count": sum(
                segment["sampled_contact_midpoint_count"] for segment in segments
            ),
            "sampled_contact_endpoint_count_including_shared_endpoints": endpoint_contacts,
            "first_safety_alert_s_m": _rounded(first_safety),
            "first_contact_possible_s_m": _rounded(first_possible),
            "first_sampled_contact_s_m": _rounded(first_contact),
            "safety_alert_lead_before_sampled_contact_m": (
                _rounded(first_contact - first_safety)
                if first_safety is not None and first_contact is not None else None
            ),
            "minimum_surface_distance_m": (
                minimum["surface_distance_m"] if minimum else None
            ),
            "minimum_surface_distance_definition": (
                "minimum among evaluated endpoints and child midpoints; not a "
                "continuous exact minimum"
            ),
            "minimum_continuous_surface_distance_lower_bound_m": continuous_lower,
            "minimum_continuous_net_clearance_lower_bound_m": (
                continuous_lower - self.config.aircraft_radius
                - self.config.safety_margin
                if continuous_lower is not None else None
            ),
            "minimum_clearance_after_aircraft_radius_m": (
                _rounded(minimum["surface_distance_m"]
                          - self.config.aircraft_radius)
                if minimum and minimum["surface_distance_m"] is not None else None
            ),
            "minimum_tree": minimum,
            "preflight_result": "REJECT_OR_REPLAN" if alert_children else "PASS",
            "failsafe_required_for_track_quality": failsafe_required,
            "timing": {
                "timestamps_supplied": times_s is not None,
                "max_track_gap_s": self.config.max_track_gap_s,
                "track_gap_count": gaps,
                "nonpositive_dt_faults": timing_faults,
                "overspeed_segment_count": overspeed,
                "max_implied_speed_mps": (
                    _rounded(max_implied_speed) if times_s is not None else None
                ),
                "interpolation": "straight line between consecutive supplied points",
            },
        }
        return {
            "schema": "mango-c1-collision-assessment-v1",
            "coordinate_frame": "caller metric right-handed x,y,z; +z up",
            "config": self.config.to_dict(),
            "tree_count": len(self.trees),
            "summary": summary,
            "segments": segments,
        }


def mission_route_points(
    mission: Mapping[str, Any],
    *,
    include_home_above: bool = True,
) -> List[Vec3]:
    """Convert approved home-relative NED waypoints to tree/world coordinates.

    ``x=north``, ``y=east``, ``relative_z=up`` and the SITE_03 world mapping is
    ``world=(home.x+east, home.y+north, home.z+up)``.  Legacy local/scene keys
    are deliberately not used as geometry inputs.
    """
    request = mission.get("start_request") or {}
    if request.get("frame") != "home_relative_ned":
        raise ValueError("only start_request.frame=home_relative_ned is supported")
    home = mission["home_site"]
    points: List[Vec3] = []
    for index, waypoint in enumerate(request.get("waypoints", [])):
        if not include_home_above and waypoint.get("name") == "home_above":
            continue
        north = float(waypoint["x"])
        east = float(waypoint["y"])
        if "relative_z" in waypoint:
            up = float(waypoint["relative_z"])
        elif "up_m" in waypoint:
            up = float(waypoint["up_m"])
        else:
            raise ValueError(f"waypoint {index} lacks relative_z/up_m")
        point = (float(home["x"]) + east,
                 float(home["y"]) + north,
                 float(home["z"]) + up)
        _finite_point(point, f"mission waypoint {index}")
        points.append(point)
    if len(points) < 2:
        raise ValueError("mission route needs at least two waypoints")
    return points


def world_point_from_ned(
    position_ned: Sequence[float],
    home_ned: Sequence[float],
    home_site: Mapping[str, float],
) -> Vec3:
    """PX4 NED -> final_trees/Gazebo +Z-up world, using committed home.

    ``x=north, y=east, z=down``; the synthetic world maps east to +x and
    north to +y.  ``home_site.z`` is the visual/terrain reference used by
    :func:`mission_route_points`, not a GPS/georeferenced altitude.
    """
    if len(position_ned) != 3 or len(home_ned) != 3:
        raise ValueError("position_ned and home_ned must each contain 3 values")
    north = float(position_ned[0]) - float(home_ned[0])
    east = float(position_ned[1]) - float(home_ned[1])
    up = -(float(position_ned[2]) - float(home_ned[2]))
    point = (float(home_site["x"]) + east,
             float(home_site["y"]) + north,
             float(home_site["z"]) + up)
    return _finite_point(point, "world position")


@dataclass(frozen=True)
class SafetyDecision:
    state: str
    action: str
    speed_limit_mps: float
    reason: str
    clearance_lower_bound_m: Optional[float]
    braking_distance_m: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def decide_action(
    clearance_lower_bound_m: float,
    speed_mps: float,
    config: Optional[CollisionConfig] = None,
    *,
    tracker_healthy: bool = True,
    environment_valid: bool = True,
    data_age_s: float = 0.0,
    failsafe_mode: str = "hover",
) -> SafetyDecision:
    """Return a pure decision; the caller owns setpoints and failsafe execution.

    ``clearance_lower_bound_m`` must already include the aircraft radius,
    desired margin and any applicable half-step bound for the upcoming path.
    Non-finite clearance, stale data, invalid tree data or an unhealthy tracker
    produces FAILSAFE.  ``failsafe_mode`` selects only the requested semantic
    action (``hover`` or ``rtl``); no MAVLink command is emitted here.
    """
    cfg = config or CollisionConfig()
    if failsafe_mode not in {"hover", "rtl"}:
        raise ValueError("failsafe_mode must be 'hover' or 'rtl'")
    try:
        clearance = float(clearance_lower_bound_m)
        speed = float(speed_mps)
        age = float(data_age_s)
    except (TypeError, ValueError):
        clearance, speed, age = math.nan, math.nan, math.nan

    common = {
        "clearance_lower_bound_m": _rounded(clearance),
        "braking_distance_m": _rounded(cfg.braking_distance(speed)),
    }
    unhealthy = (
        not tracker_healthy or not environment_valid or
        math.isnan(clearance) or clearance == -math.inf or
        not math.isfinite(speed) or speed < 0.0 or
        not math.isfinite(age) or age < 0.0 or
        age > cfg.max_data_age_s
    )
    if unhealthy:
        reason = "stale_invalid_tracking_or_environment"
        return SafetyDecision(
            "FAILSAFE", f"failsafe_{failsafe_mode}", 0.0, reason,
            common["clearance_lower_bound_m"], None,
        )

    braking = cfg.braking_distance(speed)
    max_braking = cfg.braking_distance(cfg.max_speed)
    approach_distance = max_braking + cfg.approach_buffer_m
    if clearance <= EPS:
        return SafetyDecision(
            "HOVER", "hold_position", 0.0,
            "safety_envelope_reached_or_conservatively_unresolved",
            common["clearance_lower_bound_m"], common["braking_distance_m"],
        )

    overspeed = speed > cfg.max_speed + EPS
    if clearance <= braking + EPS:
        return SafetyDecision(
            "HOVER", "hold_position", 0.0,
            "current_speed_braking_distance_exceeds_remaining_alert_distance",
            common["clearance_lower_bound_m"], common["braking_distance_m"],
        )
    if overspeed or clearance <= approach_distance + EPS:
        # Solve d = v*t_reaction + v^2/(2*a) for the largest stop-safe speed.
        reaction = cfg.reaction_time_s
        acceleration = cfg.brake_deceleration
        safe_speed = acceleration * (
            math.sqrt(reaction * reaction + 2.0 * clearance / acceleration)
            - reaction
        )
        if overspeed:
            limit = min(cfg.max_speed, max(0.0, safe_speed))
            reason = "overspeed_reduce_to_configured_maximum"
        else:
            # Never accelerate a slower vehicle up to the safe-speed root.
            limit = min(speed, cfg.approach_speed, max(0.0, safe_speed))
            reason = "approach_speed_limit_active"
        return SafetyDecision(
            "DECELERATE", "decelerate", limit, reason,
            common["clearance_lower_bound_m"], common["braking_distance_m"],
        )

    return SafetyDecision(
        "GO", "continue", cfg.max_speed, "clearance_exceeds_approach_distance",
        common["clearance_lower_bound_m"], common["braking_distance_m"],
    )


def decide_path_action(
    assessment: Mapping[str, Any],
    current_s_m: float,
    speed_mps: float,
    config: Optional[CollisionConfig] = None,
    *,
    tracker_healthy: bool = True,
    environment_valid: bool = True,
    data_age_s: float = 0.0,
    failsafe_mode: str = "hover",
) -> Dict[str, Any]:
    """Path-level wrapper using remaining route distance to the first alert.

    Unlike Euclidean distance to a lateral tree, this respects whether the
    planned path actually reaches the inflated envelope.  ``current_s_m`` is
    distance along the assessed path.  The returned dictionary is JSON-ready
    and contains no command side effects.
    """
    cfg = config or CollisionConfig()
    try:
        current_s = float(current_s_m)
    except (TypeError, ValueError):
        current_s = math.nan
    summary = assessment.get("summary") or {}
    first_alert_s = summary.get("first_safety_alert_s_m")
    track_fault = bool(summary.get("failsafe_required_for_track_quality"))
    try:
        route_length = float(summary.get("route_length_m"))
    except (TypeError, ValueError):
        route_length = math.nan
    progress_valid = (
        math.isfinite(current_s) and math.isfinite(route_length) and
        -EPS <= current_s <= route_length + 1e-6
    )
    if not progress_valid:
        decision = decide_action(
            math.nan, speed_mps, cfg, tracker_healthy=False,
            environment_valid=environment_valid, data_age_s=data_age_s,
            failsafe_mode=failsafe_mode,
        )
        payload = decision.to_dict()
        payload["reason"] = "invalid_path_progress_outside_assessed_route"
    elif track_fault:
        decision = decide_action(
            math.nan, speed_mps, cfg, tracker_healthy=False,
            environment_valid=environment_valid, data_age_s=data_age_s,
            failsafe_mode=failsafe_mode,
        )
        payload = decision.to_dict()
        payload["reason"] = "track_time_gap_or_nonpositive_dt"
    elif first_alert_s is None:
        decision = decide_action(
            math.inf, speed_mps, cfg, tracker_healthy=tracker_healthy,
            environment_valid=environment_valid, data_age_s=data_age_s,
            failsafe_mode=failsafe_mode,
        )
        payload = decision.to_dict()
    else:
        remaining = (math.inf if math.isnan(current_s)
                      else max(0.0, float(first_alert_s) - current_s))
        if math.isnan(current_s):
            remaining = math.nan
        decision = decide_action(
            remaining, speed_mps, cfg, tracker_healthy=tracker_healthy,
            environment_valid=environment_valid, data_age_s=data_age_s,
            failsafe_mode=failsafe_mode,
        )
        payload = decision.to_dict()
        if current_s > float(first_alert_s) + EPS and payload["state"] != "FAILSAFE":
            payload["state"] = "HOVER"
            payload["action"] = "hold_position"
            payload["speed_limit_mps"] = 0.0
            payload["reason"] = "already_inside_conservative_alert_region"
    payload.update({
        "current_s_m": _rounded(current_s),
        "first_safety_alert_s_m": first_alert_s,
        "remaining_alert_distance_m": (
            payload["clearance_lower_bound_m"]
            if first_alert_s is not None else None
        ),
        "failsafe_mode_semantic_only": failsafe_mode,
        "mavlink_sent": False,
    })
    return payload


def assessment_json(payload: Mapping[str, Any]) -> str:
    """Stable, human-readable JSON encoding for audits and evidence."""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2,
                      allow_nan=False) + "\n"
