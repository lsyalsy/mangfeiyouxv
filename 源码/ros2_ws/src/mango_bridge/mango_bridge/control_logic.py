#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实时 SITL 控制网关的纯逻辑部分：启动检查、参数边界与请求幂等。

不导入 rclpy，不发送任何命令。所有时间由调用方传入，便于无飞行器测试。
本模块只允许空场景 SITL；真机/HITL 必须另立安全审查和执行器实现。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
import threading
import time
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from .mission_logic import (
    MissionConfig,
    Waypoint,
    WaypointValidationError,
    parse_waypoints,
)

CONTROL_ACTIONS = frozenset({"start", "pause", "resume", "rtl"})
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,100}$")
MAX_WAYPOINTS = 12
MAX_RELATIVE_ALTITUDE_M = 30.0
MAX_HORIZONTAL_RADIUS_M = 80.0
MIN_RELATIVE_ALTITUDE_M = 2.0
MAX_WAYPOINT_TIMEOUT_S = 180.0


class ControlValidationError(ValueError):
    """请求格式、坐标系、参数或状态转换不合法。"""


class ControlConflict(RuntimeError):
    """当前飞行器/任务状态不允许该操作。"""


class AuthenticationError(PermissionError):
    """控制 Token 缺失或错误。"""


def validate_request_id(request_id: object) -> str:
    if not isinstance(request_id, str) or not REQUEST_ID_RE.fullmatch(request_id):
        raise ControlValidationError(
            "request_id 需为 8~100 位字母、数字、点、下划线、冒号或连字符"
        )
    return request_id


def validate_timestamp(request_timestamp: object, now: Optional[float] = None,
                       max_skew_s: float = 30.0) -> float:
    """拒绝明显过期/未来请求；网关仍以 request_id 防重放。"""
    if isinstance(request_timestamp, bool) or not isinstance(request_timestamp, (int, float)):
        raise ControlValidationError("timestamp 必须是 Unix 秒数值")
    value = float(request_timestamp)
    if not math.isfinite(value):
        raise ControlValidationError("timestamp 必须是有限数值")
    current = time.time() if now is None else float(now)
    if abs(current - value) > max_skew_s:
        raise AuthenticationError("请求时间戳超出允许偏差，请检查本机时钟")
    return value


def validate_start_request(payload: Mapping[str, Any], home_ned: Sequence[float],
                           config: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """校验相对 home 的任务，转换为 PX4 本地 NED 绝对 z。

    只接受 ``frame=home_relative_ned``：x=北、y=东、relative_z=向上。
    也接受 ``x/y/z`` 作为 relative_z 的兼容写法，但绝不接受 ENU、GPS 或
    旧事件坐标。返回可直接交给 MissionController 的字典。
    """
    if not isinstance(payload, Mapping):
        raise ControlValidationError("请求体必须是 JSON 对象")
    frame = payload.get("frame", "home_relative_ned")
    if frame not in {"home_relative_ned", "relative_ned"}:
        raise ControlValidationError(
            "只接受 frame=home_relative_ned；禁止直接使用 ENU/GPS/旧事件坐标"
        )
    raw_points = payload.get("waypoints")
    if not isinstance(raw_points, list) or not 2 <= len(raw_points) <= MAX_WAYPOINTS:
        raise ControlValidationError(f"航点数量需为 2~{MAX_WAYPOINTS}")
    if len(home_ned) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(float(v))
                                     for v in home_ned):
        raise ControlConflict("home NED 无效，拒绝生成绝对航点")

    settings = dict(config or {})
    altitude = _bounded_number(payload.get("takeoff_altitude_m", 5.0),
                              "takeoff_altitude_m", MIN_RELATIVE_ALTITUDE_M,
                              MAX_RELATIVE_ALTITUDE_M)
    radius = _bounded_number(payload.get("geofence_radius_m", 60.0),
                             "geofence_radius_m", 10.0, MAX_HORIZONTAL_RADIUS_M)
    max_altitude = _bounded_number(payload.get("max_altitude_m", 30.0),
                                   "max_altitude_m", altitude, MAX_RELATIVE_ALTITUDE_M)
    timeout = _bounded_number(payload.get("waypoint_timeout_s", 60.0),
                              "waypoint_timeout_s", 5.0, MAX_WAYPOINT_TIMEOUT_S)
    hold = _bounded_number(payload.get("default_hold_s", 2.0),
                           "default_hold_s", 0.0, 60.0)
    settings.update({
        "takeoff_altitude_m": altitude,
        "geofence_radius_m": radius,
        "max_altitude_m": max_altitude,
        "waypoint_timeout_s": timeout,
        "default_hold_s": hold,
        "require_offboard_confirmation_for_arm": True,
        "rtl_after_mission": True,
        "odom_timeout_s": 1.0,
    })
    mission_config = MissionConfig.from_mapping(settings)

    converted = []
    for index, point in enumerate(raw_points):
        if not isinstance(point, Mapping):
            raise ControlValidationError(f"waypoints[{index}] 必须是对象")
        x = _finite_point_value(point.get("x"), f"waypoints[{index}].x")
        y = _finite_point_value(point.get("y"), f"waypoints[{index}].y")
        relative_z = point.get("relative_z", point.get("z"))
        rel_z = _finite_point_value(relative_z, f"waypoints[{index}].relative_z")
        if not MIN_RELATIVE_ALTITUDE_M <= rel_z <= max_altitude:
            raise ControlValidationError(
                f"waypoints[{index}] 相对高度须在 {MIN_RELATIVE_ALTITUDE_M}~{max_altitude} m"
            )
        horizontal = math.hypot(x, y)
        if horizontal > radius:
            raise ControlValidationError(
                f"waypoints[{index}] 距 home 水平距离 {horizontal:.1f} m > {radius:.1f} m"
            )
        yaw = _finite_point_value(point.get("yaw", 0.0), f"waypoints[{index}].yaw")
        if abs(yaw) > math.pi:
            raise ControlValidationError(f"waypoints[{index}].yaw 必须在 [-π, π]")
        hold_s = point.get("hold_s", hold)
        hold_s = _bounded_number(hold_s, f"waypoints[{index}].hold_s", 0.0, 60.0)
        timeout_s = point.get("timeout_s", timeout)
        timeout_s = _bounded_number(timeout_s, f"waypoints[{index}].timeout_s",
                                    5.0, MAX_WAYPOINT_TIMEOUT_S)
        converted.append({
            "name": str(point.get("name", f"WP{index + 1}"))[:60],
            "x": float(home_ned[0]) + x,
            "y": float(home_ned[1]) + y,
            "z": float(home_ned[2]) - rel_z,
            "yaw": yaw,
            "hold_s": hold_s,
            "timeout_s": timeout_s,
        })
    # 至少四个航点用于验收；普通启动允许 2 个，但演示脚本使用 4 个。
    waypoints = parse_waypoints({"frame": "ned", "waypoints": converted})
    return {"waypoints": waypoints, "config": mission_config, "frame": "ned",
            "home_ned": tuple(float(v) for v in home_ned)}


def ensure_approved_start(validated: Mapping[str, Any], approved: Mapping[str, Any]) -> None:
    """比较经同一 home/默认值校验后的完整任务，阻止任何字段级绕过。"""
    requested_points = [vars(point) for point in validated["waypoints"]]
    approved_points = [vars(point) for point in approved["waypoints"]]
    if (requested_points != approved_points
            or validated["config"].__dict__ != approved["config"].__dict__):
        raise ControlValidationError(
            "果园网关只接受服务端已批准的 ORCHARD_SITE03_ROAD_LOOP_V1 航线与配置"
        )


def _finite_point_value(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ControlValidationError(f"{label} 必须是数值")
    value = float(value)
    if not math.isfinite(value):
        raise ControlValidationError(f"{label} 必须是有限数值")
    return value


def _bounded_number(value: Any, label: str, minimum: float, maximum: float) -> float:
    number = _finite_point_value(value, label)
    if not minimum <= number <= maximum:
        raise ControlValidationError(f"{label} 必须在 {minimum}~{maximum} 范围内")
    return number


@dataclass
class PreflightSnapshot:
    armed: Optional[bool]
    preflight_pass: Optional[bool]
    failsafe: bool
    odom_fresh: bool
    home_stable: bool
    nav_state: Optional[int] = None
    status_fresh: bool = True

    def rejection_reasons(self, mission_active: bool = False) -> list[str]:
        if mission_active:
            return ["已有任务处于活动状态，禁止重复启动"]
        reasons = []
        if not self.status_fresh:
            reasons.append("VehicleStatus 超过 3 s 未更新，拒绝解锁/启动")
        if self.armed is not False:
            reasons.append("飞行器必须明确为 disarmed；armed=None/True 均禁止启动")
        if self.preflight_pass is not True:
            reasons.append("PX4 pre_flight_checks_pass 尚未为 true")
        if self.failsafe:
            reasons.append("PX4 failsafe=true")
        if not self.odom_fresh:
            reasons.append("里程计无效或超过 1 s 未更新")
        if not self.home_stable:
            reasons.append("home 尚未稳定（需要连续静止样本且无 reset）")
        return reasons


@dataclass
class CommandRecord:
    request_id: str
    action: str
    status: str
    result: Dict[str, Any]
    created_at: float = field(default_factory=time.time)


class IdempotencyLedger:
    """线程安全的有界 request_id 账本；重复请求返回首次结果。"""

    def __init__(self, ttl_s: float = 3600.0, max_records: int = 2000) -> None:
        self.ttl_s = ttl_s
        self.max_records = max_records
        self._records: Dict[str, CommandRecord] = {}
        self._lock = threading.RLock()

    def get(self, request_id: str) -> Optional[CommandRecord]:
        with self._lock:
            record = self._records.get(request_id)
            if record and time.time() - record.created_at <= self.ttl_s:
                return record
            if record:
                self._records.pop(request_id, None)
            return None

    def put(self, record: CommandRecord) -> None:
        with self._lock:
            self._records[record.request_id] = record
            if len(self._records) > self.max_records:
                oldest = sorted(self._records.values(), key=lambda r: r.created_at)
                for item in oldest[:len(oldest) - self.max_records]:
                    self._records.pop(item.request_id, None)

    def reserve(self, request_id: str, action: str) -> Tuple[Optional[CommandRecord], bool]:
        """原子占位：返回 (已有记录, 是否新占位)；并发同 ID 只有一个 True。"""
        validate_request_id(request_id)
        with self._lock:
            existing = self.get(request_id)
            if existing:
                if existing.action != action:
                    raise ControlConflict("同一 request_id 不能用于不同动作")
                return existing, False
            record = CommandRecord(request_id, action, "PENDING", {})
            self.put(record)
            return record, True

    def execute_once(self, request_id: str, action: str, callback) -> Tuple[Dict[str, Any], bool]:
        """同一 ID 且同 action 才复用；ID 复用于不同 action 必须拒绝。"""
        validate_request_id(request_id)
        with self._lock:
            existing = self.get(request_id)
            if existing:
                if existing.action != action:
                    raise ControlConflict("同一 request_id 不能用于不同动作")
                return dict(existing.result), True
            result = callback()
            record = CommandRecord(request_id, action, "accepted", dict(result))
            self.put(record)
            return dict(result), False


def flight_status_from_nav_state(nav_state: Optional[int]) -> str:
    return {
        1: "MANUAL", 4: "HOLD", 5: "AUTO_RTL", 14: "OFFBOARD",
        17: "AUTO_LAND", 18: "AUTO_MISSION",
    }.get(nav_state, f"NAV_{nav_state}" if nav_state is not None else "UNKNOWN")
