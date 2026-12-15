#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PX4 位置 offboard 任务的无 rclpy 状态机。

时间由调用方以单调秒数传入，所有决策均为纯函数式更新（状态保存在控制器
实例中），因此可在 Windows 上用 unittest 完整覆盖。

安全边界：
- 位置、距离和高度均使用 PX4 本地 NED，不做 GPS/地图原点转换；
- 航点超时、里程计过期、地理围栏越界、Offboard 控制丢失会请求 PX4 原生
  RTL（VEHICLE_CMD_NAV_RETURN_TO_LAUNCH）；
- 本模块不能替代遥控器、PX4 failsafe、防撞/避障或空域审批；
- 单机 SITL 的解锁、模式切换、航点、RTL 和落地确认已实测；HITL、真机、
  多机和果园/真实地块航线仍需另行验证与审批。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

Vec3 = Tuple[float, float, float]

# PX4 v1.15 VehicleStatus.NAVIGATION_STATE_* 的常用值。
NAV_STATE_AUTO_RTL = 5
NAV_STATE_OFFBOARD = 14

VEHICLE_CMD_DO_SET_MODE = 176
VEHICLE_CMD_NAV_RETURN_TO_LAUNCH = 20
VEHICLE_CMD_COMPONENT_ARM_DISARM = 400

OFFBOARD_MODE_PX4_CUSTOM = 6


class WaypointValidationError(ValueError):
    """航点 JSON 结构、坐标系或数值不合法。"""


class MissionStateError(RuntimeError):
    """当前任务状态不允许生成所需设定点（例如缺少 home）。"""


class MissionState(str, Enum):
    WAIT_ODOM = "WAIT_ODOM"
    WARMUP = "WARMUP"
    REQUEST_OFFBOARD = "REQUEST_OFFBOARD"
    REQUEST_ARM = "REQUEST_ARM"
    TAKEOFF = "TAKEOFF"
    NAVIGATE = "NAVIGATE"
    HOLD = "HOLD"
    PAUSED = "PAUSED"
    RTL = "RTL"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


# 需要有效位置且正在控制飞行器的状态。COMPLETE 在“不自动 RTL”模式下仍会
# 持续发送最后位置设定点，因此也属于受监控的位置飞行状态。
_ACTIVE_FLIGHT_STATES = frozenset({
    MissionState.TAKEOFF,
    MissionState.NAVIGATE,
    MissionState.HOLD,
    MissionState.PAUSED,
    MissionState.COMPLETE,
})


@dataclass(frozen=True)
class Waypoint:
    x: float
    y: float
    z: float
    yaw: float = 0.0
    hold_s: Optional[float] = None
    timeout_s: Optional[float] = None
    name: str = ""

    def as_tuple(self) -> Vec3:
        return (self.x, self.y, self.z)


@dataclass(frozen=True)
class PositionSetpoint:
    x: float
    y: float
    z: float
    yaw: float = 0.0


@dataclass(frozen=True)
class MissionStep:
    state: MissionState
    previous_state: MissionState
    now_s: float
    changed: bool = False
    event: str = ""
    message: str = ""
    action: str = ""
    setpoint: Optional[PositionSetpoint] = None

    @property
    def wants_position_stream(self) -> bool:
        # COMPLETE 在 rtl_after_mission=false 时仍需持续发送最后位置。
        return self.setpoint is not None and self.state not in (
            MissionState.RTL,
            MissionState.FAILED,
        )


@dataclass
class MissionConfig:
    arrival_radius_m: float = 1.2
    arrival_z_tolerance_m: float = 1.0
    default_hold_s: float = 3.0
    waypoint_timeout_s: float = 60.0
    takeoff_altitude_m: float = 5.0
    takeoff_timeout_s: float = 30.0
    command_retry_s: float = 2.0
    startup_timeout_s: float = 20.0
    stream_before_offboard_s: float = 1.0
    offboard_to_arm_delay_s: float = 0.5
    require_offboard_confirmation_for_arm: bool = False
    offboard_loss_grace_s: float = 0.5
    odom_timeout_s: float = 1.0
    geofence_radius_m: float = 150.0
    max_altitude_m: float = 60.0
    rtl_after_mission: bool = True

    @classmethod
    def from_mapping(cls, values: Optional[Mapping[str, Any]]) -> "MissionConfig":
        if not values:
            return cls()
        allowed = set(cls.__dataclass_fields__)
        unknown = sorted(set(values) - allowed)
        if unknown:
            raise ValueError(f"未知任务参数：{unknown}")
        converted: Dict[str, Any] = {}
        for key, field_info in cls.__dataclass_fields__.items():
            if key not in values:
                continue
            value = values[key]
            if field_info.type is bool or isinstance(getattr(cls(), key), bool):
                if not isinstance(value, bool):
                    raise ValueError(f"参数 {key} 必须是 bool")
                converted[key] = value
            else:
                if isinstance(value, bool):
                    raise ValueError(f"参数 {key} 必须是数值，不能是 bool")
                converted[key] = float(value)
        config = cls(**converted)
        config.validate()
        return config

    def validate(self) -> None:
        positive = {
            "arrival_radius_m": self.arrival_radius_m,
            "arrival_z_tolerance_m": self.arrival_z_tolerance_m,
            "waypoint_timeout_s": self.waypoint_timeout_s,
            "takeoff_altitude_m": self.takeoff_altitude_m,
            "takeoff_timeout_s": self.takeoff_timeout_s,
            "command_retry_s": self.command_retry_s,
            "startup_timeout_s": self.startup_timeout_s,
            "odom_timeout_s": self.odom_timeout_s,
        }
        for name, value in positive.items():
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"参数 {name} 必须是有限正数，实际 {value}")
        nonnegative = {
            "default_hold_s": self.default_hold_s,
            "stream_before_offboard_s": self.stream_before_offboard_s,
            "offboard_to_arm_delay_s": self.offboard_to_arm_delay_s,
            "offboard_loss_grace_s": self.offboard_loss_grace_s,
            "geofence_radius_m": self.geofence_radius_m,
            "max_altitude_m": self.max_altitude_m,
        }
        for name, value in nonnegative.items():
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"参数 {name} 必须是有限非负数，实际 {value}")


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WaypointValidationError(f"{label} 必须是数值，实际 {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise WaypointValidationError(f"{label} 必须是有限数值")
    return number


def parse_waypoints(
    data: Any,
    default_hold_s: float = 3.0,
) -> List[Waypoint]:
    """解析航点 JSON 对象/数组。

    支持两种顶层形式::

        {"frame": "ned", "waypoints": [...]}
        [...]

    每个航点必需 ``x/y/z``，可选 ``yaw``（弧度）、``hold_s``、
    ``timeout_s``、``name``。只接受显式或默认的 NED；拒绝把 ENU 坐标
    静默当作 NED。未识别的额外字段保留在 JSON 中但不参与控制。
    """
    if isinstance(data, dict):
        frame = data.get("frame", data.get("coordinate_frame", "ned"))
        raw_waypoints = data.get("waypoints")
    elif isinstance(data, list):
        frame = "ned"
        raw_waypoints = data
    else:
        raise WaypointValidationError("航点 JSON 顶层必须是对象或数组")

    if not isinstance(frame, str) or frame.strip().lower() not in (
        "ned", "local_ned", "px4_ned"
    ):
        raise WaypointValidationError(
            f"只接受 PX4 本地 NED 航点（frame=ned），实际 {frame!r}；"
            "请先完成地图原点/高程转换，不能直接使用 ENU 或 GPS 经纬度"
        )
    if not isinstance(raw_waypoints, list) or not raw_waypoints:
        raise WaypointValidationError("waypoints 必须是非空数组")

    default_hold = _finite_number(default_hold_s, "default_hold_s")
    if default_hold < 0:
        raise WaypointValidationError("default_hold_s 不能为负")

    waypoints: List[Waypoint] = []
    for index, raw in enumerate(raw_waypoints):
        prefix = f"waypoints[{index}]"
        if not isinstance(raw, dict):
            raise WaypointValidationError(f"{prefix} 必须是对象")
        missing = [key for key in ("x", "y", "z") if key not in raw]
        if missing:
            raise WaypointValidationError(f"{prefix} 缺少字段：{', '.join(missing)}")
        x = _finite_number(raw["x"], prefix + ".x")
        y = _finite_number(raw["y"], prefix + ".y")
        z = _finite_number(raw["z"], prefix + ".z")
        yaw = _finite_number(raw.get("yaw", 0.0), prefix + ".yaw")
        if abs(yaw) > math.pi + 1e-6:
            raise WaypointValidationError(f"{prefix}.yaw 必须是弧度，范围 [-π, π]")

        hold_s = raw.get("hold_s", None)
        if hold_s is None:
            hold_s = default_hold
        else:
            hold_s = _finite_number(hold_s, prefix + ".hold_s")
            if hold_s < 0:
                raise WaypointValidationError(f"{prefix}.hold_s 不能为负")

        timeout_s = raw.get("timeout_s", None)
        if timeout_s is not None:
            timeout_s = _finite_number(timeout_s, prefix + ".timeout_s")
            if timeout_s <= 0:
                raise WaypointValidationError(f"{prefix}.timeout_s 必须大于 0")

        name = raw.get("name", raw.get("waypoint_id", ""))
        if name is None:
            name = ""
        if not isinstance(name, (str, int)) or isinstance(name, bool):
            raise WaypointValidationError(f"{prefix}.name 必须是字符串或整数")

        waypoints.append(Waypoint(
            x=x, y=y, z=z, yaw=yaw, hold_s=hold_s,
            timeout_s=timeout_s, name=str(name),
        ))
    return waypoints


def load_waypoints(path: str | Path, default_hold_s: float = 3.0) -> List[Waypoint]:
    path_obj = Path(path)
    if not path_obj.is_file():
        raise WaypointValidationError(f"航点文件不存在：{path_obj}")
    try:
        text = path_obj.read_text(encoding="utf-8")
    except OSError as exc:
        raise WaypointValidationError(f"无法读取航点文件 {path_obj}：{exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise WaypointValidationError(
            f"航点 JSON 解析失败 {path_obj}:{exc.lineno}:{exc.colno}: {exc.msg}"
        ) from exc
    try:
        return parse_waypoints(data, default_hold_s=default_hold_s)
    except WaypointValidationError as exc:
        raise WaypointValidationError(f"{path_obj}: {exc}") from exc


def horizontal_distance(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def distance_3d(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a[:3], b[:3])))


def reached_position(
    current: Sequence[float],
    target: Sequence[float],
    arrival_radius_m: float,
    arrival_z_tolerance_m: float,
) -> bool:
    """水平距离与垂直误差分别判定，避免高度误差被水平距离掩盖。"""
    return (
        horizontal_distance(current, target) <= arrival_radius_m
        and abs(float(current[2]) - float(target[2])) <= arrival_z_tolerance_m
    )


class MissionController:
    """确定性航点/起飞/返航状态机。

    典型调用::

        step = controller.tick(
            now_s=monotonic(),
            position_ned=(x, y, z),       # 无新里程计时传 None
            odom_valid=True,
            armed=status.armed,
            nav_state=status.nav_state,
            failsafe=status.failsafe,
        )
        if step.setpoint:
            publish(step.setpoint)
        if step.action == "request_offboard": ...
    """

    def __init__(
        self,
        waypoints: Sequence[Waypoint],
        config: Optional[MissionConfig] = None,
    ) -> None:
        if not waypoints:
            raise ValueError("至少需要一个航点")
        self.waypoints = list(waypoints)
        self.config = config or MissionConfig()
        self.config.validate()

        self.state = MissionState.WAIT_ODOM
        self.previous_state = self.state
        # None 表示尚未收到第一帧；首 tick 用实际单调时钟建立时间基准，
        # 否则 time.monotonic() 的大数值会让所有启动超时立即成立。
        self.state_entered_s: Optional[float] = None
        self.now_s: Optional[float] = None
        self.home: Optional[Vec3] = None
        self.position: Optional[Vec3] = None
        self.index = 0
        self.has_armed = False
        self._waypoint_started_s = 0.0
        self._hold_until_s = 0.0
        self._last_command_s: Dict[str, float] = {}
        self._offboard_lost_since: Optional[float] = None
        self._rtl_confirmed = False
        self._last_failure = ""
        self._state_changed = False
        self._post_mission_hover = False
        self._resume_state: Optional[MissionState] = None
        self._resume_state_entered_s: Optional[float] = None
        self._pause_started_s: Optional[float] = None
        self._pause_setpoint: Optional[PositionSetpoint] = None

    @property
    def current_waypoint(self) -> Optional[Waypoint]:
        if 0 <= self.index < len(self.waypoints):
            return self.waypoints[self.index]
        return None

    @property
    def failure_reason(self) -> str:
        return self._last_failure

    @property
    def active(self) -> bool:
        return self.state in _ACTIVE_FLIGHT_STATES

    def request_rtl(self, now_s: float, reason: str) -> MissionStep:
        """供节点在外部检测到严重故障时立即请求返航。"""
        self.now_s = float(now_s)
        self._enter_rtl(reason)
        return self._build_step(self.now_s, action="rtl", message=reason)

    def pause(self, now_s: float) -> MissionStep:
        """在当前位置暂停；只允许已起飞后的 NAVIGATE/HOLD/TAKEOFF。

        暂停不改变航点 index，不发送 RTL，也不解锁/锁定。定位、failsafe 和
        Offboard 监控在 PAUSED 下仍然有效。
        """
        now = float(now_s)
        if self.state not in (MissionState.TAKEOFF, MissionState.NAVIGATE,
                              MissionState.HOLD):
            raise MissionStateError(f"当前状态 {self.state.value} 不允许暂停")
        self._resume_state = self.state
        self._resume_state_entered_s = self.state_entered_s
        self._pause_started_s = now
        if self.position is None:
            raise MissionStateError("当前无有效位置，不能暂停；请请求 RTL")
        # 冻结暂停瞬间的目标，而不是每帧追踪飘移后的当前位置。
        self._pause_setpoint = self._current_hold_setpoint(self.position)
        self._change(MissionState.PAUSED, now)
        return self._build_step(
            now, event="paused", message="任务已暂停，保持暂停位置；计时已冻结",
            setpoint=self._pause_setpoint,
        )

    def resume(self, now_s: float) -> MissionStep:
        """恢复暂停前状态，并平移所有与任务超时有关的时间基准。"""
        now = float(now_s)
        if self.state != MissionState.PAUSED or self._resume_state is None:
            raise MissionStateError(f"当前状态 {self.state.value} 不允许继续")
        if self._pause_started_s is None or now < self._pause_started_s:
            raise MissionStateError("暂停时间基准无效，不能继续")
        duration = now - self._pause_started_s
        self.state = self._resume_state
        self._state_changed = True
        self.previous_state = MissionState.PAUSED
        self.state_entered_s = (self._resume_state_entered_s or now) + duration
        self._waypoint_started_s += duration
        if self._hold_until_s != math.inf:
            self._hold_until_s += duration
        for key in ("offboard", "arm", "rtl"):
            if key in self._last_command_s:
                self._last_command_s[key] += duration
        self._offboard_lost_since = None
        self._pause_started_s = None
        self._resume_state = None
        self._resume_state_entered_s = None
        self._pause_setpoint = None
        target = self._takeoff_setpoint() if self.state == MissionState.TAKEOFF else (
            self._waypoint_setpoint(self.current_waypoint)
            if self.current_waypoint is not None and self.state != MissionState.HOLD
            else self._current_hold_setpoint(self.position)
            if self.state == MissionState.HOLD and self.position is not None
            else None
        )
        return self._build_step(
            now, event="resumed",
            message=f"已继续任务；暂停 {duration:.1f} s 不计入航点超时",
            setpoint=target,
        )

    @property
    def progress(self) -> Dict[str, Any]:
        """供控制网关输出只读快照，不暴露内部命令或 Token。"""
        waypoint = self.current_waypoint
        return {
            "mission_state": self.state.value,
            "waypoint_index": self.index,
            "waypoint_count": len(self.waypoints),
            "current_waypoint": {
                "name": waypoint.name, "x": waypoint.x, "y": waypoint.y,
                "z": waypoint.z, "hold_s": waypoint.hold_s,
            } if waypoint is not None else None,
            "failure_reason": self.failure_reason,
            "paused": self.state == MissionState.PAUSED,
        }

    def tick(
        self,
        now_s: float,
        position_ned: Optional[Sequence[float]],
        *,
        odom_valid: bool = True,
        armed: Optional[bool] = None,
        nav_state: Optional[int] = None,
        failsafe: bool = False,
        landed: Optional[bool] = None,
    ) -> MissionStep:
        now = float(now_s)
        if not math.isfinite(now):
            raise ValueError("now_s 必须是有限数值")
        if self.now_s is not None and now + 1e-9 < self.now_s:
            raise ValueError("时间不能倒退；请使用单调时钟")
        if self.state_entered_s is None:
            self.state_entered_s = now
        self.now_s = now

        position: Optional[Vec3] = None
        if position_ned is not None:
            if len(position_ned) != 3:
                raise ValueError("position_ned 必须包含 x/y/z")
            candidate = tuple(float(v) for v in position_ned)
            if all(math.isfinite(v) for v in candidate):
                position = (candidate[0], candidate[1], candidate[2])
        if not odom_valid:
            position = None
        if position is not None:
            self.position = position
        if armed is True:
            self.has_armed = True

        action = ""
        event = ""
        message = ""

        # FAILED 不再请求解锁或移动。RTL 后解除武装的 COMPLETE 是终止态，
        # 后续迟到的 AUTO_RTL/无效里程计也不能让它反复进入 RTL。
        if self.state == MissionState.FAILED:
            return self._build_step(now)
        if self.state == MissionState.COMPLETE and not self._post_mission_hover:
            return self._build_step(now, message="RTL 已结束；任务终止，不发送位置设定点")

        if self.state == MissionState.WAIT_ODOM:
            if armed is None and not self.has_armed:
                # 首次状态未知时不能默认 unarmed；先等待 VehicleStatus。
                # 超时仍未知则按可能已解锁处理，请求 RTL，绝不记录 home 后起飞。
                if now - self.state_entered_s >= self.config.startup_timeout_s:
                    self._enter_rtl("等待解锁状态超时（armed=None），按未知飞行状态请求 RTL")
                    return self._build_step(
                        now, event="arm_state_unknown",
                        message=self._last_failure, action="rtl",
                    )
                return self._build_step(now, message="等待明确的 armed=False/True 与有效里程计")
            if position is None:
                # 不能在这里无条件提前返回：若状态机曾观察到 armed，或者本帧
                # 明确 armed=True，即使首次更新就无里程计，也必须立即 RTL。
                if armed is True or self.has_armed:
                    self._enter_rtl(
                        "已解锁但无有效且新鲜的里程计，停止位置跟踪并请求 RTL"
                    )
                    return self._build_step(
                        now, event="odom_invalid",
                        message=self._last_failure, action="rtl",
                    )
                return self._build_step(
                    now, message="等待有效且新鲜的 VehicleOdometry NED 位置"
                )
            if armed is True or self.has_armed:
                # 控制器可能在空中/已解锁状态重启。当前位置不是已验证的 home，
                # 不能把它设为 home 后重新 Arm/起飞；先交给 PX4 原生 RTL。
                self.home = None
                self._enter_rtl(
                    "控制器启动时已解锁，缺少原 home/航点基准；禁止重新起飞，请求 RTL"
                )
                return self._build_step(
                    now, event="armed_restart_without_home",
                    message=self._last_failure, action="rtl",
                )
            self.home = position
            self.position = position
            self._change(MissionState.WARMUP, now)
            event = "home_set"
            message = f"已记录本地起飞点 NED={self._fmt(position)}，开始预发送位置设定点"
            return self._build_step(
                now, event=event, message=message,
                setpoint=self._current_hold_setpoint(position),
            )

        # 里程计失效：未解锁时退回等待；已解锁/飞行中立即 RTL。
        if position is None:
            if self.state == MissionState.RTL:
                if nav_state != NAV_STATE_AUTO_RTL and (
                    now - self._last_command_s.get("rtl", -1e9)
                    >= self.config.command_retry_s
                ):
                    self._last_command_s["rtl"] = now
                    action = "rtl"
                    message = "里程计无效，重发 RTL；不恢复位置设定点"
                return self._build_step(now, action=action, message=message)
            if armed is True or self.has_armed or self.state in _ACTIVE_FLIGHT_STATES:
                self._enter_rtl("里程计过期、无效或含非有限值，停止位置跟踪并请求 RTL")
                return self._build_step(
                    now, event="odom_invalid", message=self._last_failure, action="rtl"
                )
            if self.state != MissionState.WAIT_ODOM:
                self._change(MissionState.WAIT_ODOM, now)
                self.home = None
                message = "里程计在起飞前丢失，已回到 WAIT_ODOM；不会继续请求解锁"
            return self._build_step(now, message=message)

        # 地理围栏只在已经记录 home 后的飞行阶段检查。
        if self.state in _ACTIVE_FLIGHT_STATES and self.home is not None:
            reason = self._geofence_violation(position)
            if reason:
                self._enter_rtl(reason)
                return self._build_step(
                    now, event="geofence", message=reason, action="rtl"
                )

        # PX4 已自行进入 RTL 时同步状态，避免重复发航点。
        if nav_state == NAV_STATE_AUTO_RTL and self.state != MissionState.RTL:
            self._enter_rtl("检测到 PX4 已处于 AUTO_RTL，停止发送航点位置设定点")
            return self._build_step(now, message=self._last_failure)

        if failsafe and self.state in _ACTIVE_FLIGHT_STATES:
            self._enter_rtl("VehicleStatus.failsafe=true，请求 RTL；实际动作以 PX4 为准")
            return self._build_step(
                now, event="failsafe", message=self._last_failure, action="rtl"
            )

        # 飞行中 Offboard 模式丢失。给模式切换/状态上报留短暂宽限。
        if self.state in _ACTIVE_FLIGHT_STATES and nav_state is not None:
            if nav_state != NAV_STATE_OFFBOARD:
                if self._offboard_lost_since is None:
                    self._offboard_lost_since = now
                elif now - self._offboard_lost_since >= self.config.offboard_loss_grace_s:
                    self._enter_rtl(
                        f"Offboard 模式丢失（nav_state={nav_state}），请求 RTL"
                    )
                    return self._build_step(
                        now, event="offboard_lost",
                        message=self._last_failure, action="rtl",
                    )
            else:
                self._offboard_lost_since = None

        if self.state == MissionState.WARMUP:
            if now - self.state_entered_s >= self.config.stream_before_offboard_s:
                self._change(MissionState.REQUEST_OFFBOARD, now)
                self._last_command_s["offboard"] = now
                action = "request_offboard"
                message = "位置设定点已连续发送，请求 PX4 Offboard 模式（尚未验证确认）"
            setpoint = self._current_hold_setpoint(position)
            return self._build_step(now, action=action, message=message, setpoint=setpoint)

        if self.state == MissionState.REQUEST_OFFBOARD:
            confirmed = nav_state == NAV_STATE_OFFBOARD
            delay_elapsed = (
                now - self.state_entered_s >= self.config.offboard_to_arm_delay_s
            )
            can_arm = confirmed or (
                not self.config.require_offboard_confirmation_for_arm and delay_elapsed
            )
            if can_arm:
                self._change(MissionState.REQUEST_ARM, now)
                self._last_command_s["arm"] = now
                action = "arm"
                message = (
                    "已确认 Offboard，请求解锁" if confirmed
                    else "按配置在模式确认前继续标准 Offboard→Arm 顺序；请求解锁"
                )
            else:
                if now - self.state_entered_s >= self.config.startup_timeout_s:
                    self._fail("请求 Offboard 超时；不解锁，请检查 px4_msgs/话题/QoS/PX4 状态")
                    return self._build_step(now, message=self._last_failure)
                if now - self._last_command_s.get("offboard", -1e9) >= self.config.command_retry_s:
                    self._last_command_s["offboard"] = now
                    action = "request_offboard"
                    message = "重发 Offboard 模式请求"
            return self._build_step(
                now, action=action, message=message,
                setpoint=self._current_hold_setpoint(position),
            )

        if self.state == MissionState.REQUEST_ARM:
            if armed and self.home is None:
                # 正常 WAIT_ODOM 会先建立 home；这里是防御性兜底，绝不回退
                # 到 (0,0,0) 后继续起飞。节点捕获该状态并请求 PX4 RTL。
                self._enter_rtl("REQUEST_ARM 时缺少已验证 home，禁止从本地原点起飞")
                return self._build_step(
                    now, event="missing_home", message=self._last_failure, action="rtl"
                )
            if armed:
                self.has_armed = True
                self._change(MissionState.TAKEOFF, now)
                self._waypoint_started_s = now
                message = "已确认解锁，起飞至安全高度"
                return self._build_step(
                    now, message=message, setpoint=self._takeoff_setpoint()
                )
            else:
                if now - self.state_entered_s >= self.config.startup_timeout_s:
                    if self.has_armed:
                        self._enter_rtl("解锁后状态确认丢失/起飞前状态异常，请求 RTL")
                        return self._build_step(
                            now, event="arm_state_lost",
                            message=self._last_failure, action="rtl",
                        )
                    self._fail("解锁确认超时；未观察到 armed，不再重试，请检查 preflight/安全开关/参数")
                    return self._build_step(now, message=self._last_failure)
                if now - self._last_command_s.get("arm", -1e9) >= self.config.command_retry_s:
                    self._last_command_s["arm"] = now
                    action = "arm"
                    message = "重发解锁请求"
            return self._build_step(
                now, action=action, message=message,
                setpoint=self._current_hold_setpoint(position),
            )

        if self.state == MissionState.TAKEOFF:
            target = self._takeoff_setpoint()
            if reached_position(position, (target.x, target.y, target.z),
                                self.config.arrival_radius_m,
                                self.config.arrival_z_tolerance_m):
                self.index = 0
                self._waypoint_started_s = now
                self._change(MissionState.NAVIGATE, now)
                message = "已到起飞安全高度，开始执行航点"
            elif now - self.state_entered_s >= self.config.takeoff_timeout_s:
                self._enter_rtl("起飞/到达安全高度超时，请求 RTL")
                return self._build_step(
                    now, event="takeoff_timeout", message=self._last_failure,
                    action="rtl",
                )
            return self._build_step(now, message=message, setpoint=target)

        if self.state == MissionState.NAVIGATE:
            waypoint = self.current_waypoint
            if waypoint is None:
                self._enter_rtl("航点索引越界，请求 RTL")
                return self._build_step(now, message=self._last_failure, action="rtl")
            target = self._waypoint_setpoint(waypoint)
            if reached_position(position, waypoint.as_tuple(),
                                self.config.arrival_radius_m,
                                self.config.arrival_z_tolerance_m):
                self._change(MissionState.HOLD, now)
                hold_s = waypoint.hold_s
                if hold_s is None:
                    hold_s = self.config.default_hold_s
                self._hold_until_s = now + float(hold_s)
                message = (
                    f"到达航点 {self.index}（{waypoint.name or '未命名'}），"
                    f"悬停 {float(hold_s):.1f} s"
                )
                return self._build_step(now, message=message, setpoint=target)

            timeout_s = waypoint.timeout_s or self.config.waypoint_timeout_s
            if now - self._waypoint_started_s >= timeout_s:
                self._enter_rtl(
                    f"航点 {self.index} 在 {timeout_s:.1f} s 内未到达，请求 RTL"
                )
                return self._build_step(
                    now, event="waypoint_timeout", message=self._last_failure,
                    action="rtl",
                )
            return self._build_step(now, setpoint=target)

        if self.state == MissionState.PAUSED:
            # 持续使用暂停瞬间的目标；不跟随位置漂移、不推进 index、不检查
            # 航点/hold 超时。上方 odom、failsafe、AUTO_RTL、Offboard 与
            # 围栏检查仍先执行。
            if self._pause_setpoint is None:
                self._enter_rtl("暂停状态缺少冻结设定点，请求 RTL")
                return self._build_step(now, action="rtl", message=self._last_failure)
            return self._build_step(
                now, message="任务暂停中；保持暂停位置，等待继续或 RTL",
                setpoint=self._pause_setpoint,
            )

        if self.state == MissionState.HOLD:
            waypoint = self.current_waypoint
            if waypoint is None:
                self._enter_rtl("悬停时航点索引越界，请求 RTL")
                return self._build_step(now, message=self._last_failure, action="rtl")
            target = self._waypoint_setpoint(waypoint)
            if now >= self._hold_until_s:
                self.index += 1
                if self.index < len(self.waypoints):
                    self._change(MissionState.NAVIGATE, now)
                    self._waypoint_started_s = now
                    message = f"悬停结束，前往航点 {self.index}"
                    target = self._waypoint_setpoint(self.current_waypoint)
                    return self._build_step(now, message=message, setpoint=target)
                if self.config.rtl_after_mission:
                    self._enter_rtl("全部航点完成，请求 RTL 并等待 PX4 自动降落/解锁")
                    return self._build_step(
                        now, event="mission_complete", message=self._last_failure,
                        action="rtl",
                    )
                # COMPLETE 仍保留最后位置设定点，由节点继续发送，避免退出 Offboard。
                self._change(MissionState.COMPLETE, now)
                self._hold_until_s = math.inf
                self._post_mission_hover = True
                message = "全部航点完成；按配置在最后航点持续悬停（不自动返航）"
                return self._build_step(now, message=message, setpoint=target)
            return self._build_step(now, setpoint=target)

        if self.state == MissionState.COMPLETE:
            # 只有 rtl_after_mission=false 的航点完成才继续发最后位置；
            # RTL 后解除 armed 进入的 COMPLETE 不发任何航点设定点。
            if self._post_mission_hover:
                return self._build_step(
                    now, setpoint=self._waypoint_setpoint(self.waypoints[-1])
                )
            return self._build_step(now, message="已完成 RTL；停止任务设定点流")

        if self.state == MissionState.RTL:
            if nav_state == NAV_STATE_AUTO_RTL:
                self._rtl_confirmed = True
            if self.has_armed and armed is False and landed is True:
                # 同时观察到解除武装和 PX4 landed=true，才结束任务。单独
                # armed=False 可能是空中异常解锁，不能恢复航点设定点。
                self._change(MissionState.COMPLETE, now)
                self._post_mission_hover = False
                return self._build_step(
                    now, event="rtl_landed_and_disarmed",
                    message="RTL 后已确认 landed=true 且 armed=False；任务结束，停止位置设定点",
                )
            if self.has_armed and armed is False:
                # 解除武装不等于已确认落地：飞行中状态异常也可能导致 unlock。
                # 保持 RTL 保护与当前状态，不进入 COMPLETE、不恢复位置流。
                message = (
                    "RTL 中检测到 armed=False，但尚无落地确认；"
                    "保持 RTL 状态，请立即监视高度/位置并准备人工接管"
                )
            if nav_state != NAV_STATE_AUTO_RTL and (
                now - self._last_command_s.get("rtl", -1e9)
                >= self.config.command_retry_s
            ):
                self._last_command_s["rtl"] = now
                action = "rtl"
                message = "尚未确认 AUTO_RTL，重发 RTL 命令"
            return self._build_step(now, action=action, message=message)

        return self._build_step(now)

    def _change(self, state: MissionState, now: float) -> None:
        self.previous_state = self.state
        self.state = state
        self.state_entered_s = now
        self._state_changed = True
        if state != MissionState.RTL:
            self._offboard_lost_since = None

    def _fail(self, reason: str) -> None:
        self._last_failure = reason
        self._change(MissionState.FAILED, self.now_s)

    def _enter_rtl(self, reason: str) -> None:
        if self.state == MissionState.RTL:
            return
        self._last_failure = reason
        self._change(MissionState.RTL, self.now_s)
        self._last_command_s["rtl"] = self.now_s
        self._rtl_confirmed = False
        # 任何 RTL 都终止“任务结束后继续悬停”的意图；即使之后复用 COMPLETE
        # 表示已解除 armed，也不能恢复航点设定点流。
        self._post_mission_hover = False

    def _geofence_violation(self, position: Vec3) -> str:
        assert self.home is not None
        radius_limit = self.config.geofence_radius_m
        if radius_limit > 0:
            distance = horizontal_distance(position, self.home)
            if distance > radius_limit:
                return (
                    f"水平地理围栏越界：距起飞点 {distance:.1f} m > "
                    f"{radius_limit:.1f} m，请求 RTL"
                )
        altitude_limit = self.config.max_altitude_m
        if altitude_limit > 0:
            # home[2] 是起飞点的本地 NED 向下坐标；不能直接把 -position.z
            # 当作相对起飞点高度，否则地形/本地原点非零时会误判。
            altitude = self.home[2] - position[2]
            if altitude > altitude_limit:
                return (
                    f"高度围栏越界：相对高度 {altitude:.1f} m > "
                    f"{altitude_limit:.1f} m，请求 RTL"
                )
        return ""

    def _takeoff_setpoint(self) -> PositionSetpoint:
        if self.home is None:
            # 禁止以本地原点作为隐式 home；调用方必须先建立有效 home。
            raise MissionStateError("缺少 home，不能生成起飞设定点")
        home = self.home
        # PX4 本地原点不一定与起飞面重合（实测 default world 的 home.z 可约
        # -2.5 m，山地场景更不能假定为 0）。起飞高度必须相对记录的 home.z，
        # x/y 仍锁定首次有效定位，避免在 home 以东/北的本地原点正上方起飞。
        return PositionSetpoint(
            x=home[0], y=home[1],
            z=home[2] - self.config.takeoff_altitude_m, yaw=0.0
        )

    @staticmethod
    def _waypoint_setpoint(waypoint: Waypoint) -> PositionSetpoint:
        return PositionSetpoint(waypoint.x, waypoint.y, waypoint.z, waypoint.yaw)

    @staticmethod
    def _current_hold_setpoint(position: Vec3) -> PositionSetpoint:
        return PositionSetpoint(position[0], position[1], position[2], 0.0)

    @staticmethod
    def _fmt(position: Vec3) -> str:
        return f"({position[0]:.2f}, {position[1]:.2f}, {position[2]:.2f})"

    def _build_step(
        self,
        now: float,
        *,
        event: str = "",
        message: str = "",
        action: str = "",
        setpoint: Optional[PositionSetpoint] = None,
    ) -> MissionStep:
        changed = self._state_changed
        self._state_changed = False
        return MissionStep(
            state=self.state,
            previous_state=self.previous_state,
            now_s=now,
            changed=changed,
            event=event,
            message=message,
            action=action,
            setpoint=setpoint,
        )
