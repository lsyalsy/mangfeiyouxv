#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SITL-only 实时飞行控制网关。

在 PX4 Offboard 节点的 10 Hz ROS 定时器内串行执行任务状态机；HTTP 线程只
投递有界命令。网关绑定 WSL 回环，使用请求头 Token、时间戳、request_id 和
审计。无 MQTT 依赖，也没有任何 MAVLink 直通或空中 disarm 接口。
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import queue
import re
import signal
import threading
import time
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

import rclpy
from px4_msgs.msg import VehicleStatus

from .collision_guard import CollisionConfig, CollisionGuard, world_point_from_ned
from .control_logic import (
    AuthenticationError,
    CONTROL_ACTIONS,
    ControlConflict,
    ControlValidationError,
    PreflightSnapshot,
    flight_status_from_nav_state,
    validate_request_id,
    ensure_approved_start,
    validate_start_request,
    validate_timestamp,
)
from .mission_logic import MissionController, MissionState, MissionStateError
from .orchard_coords import scene_pose
from .orchard_safety import home_stability, position_jump_fault
from .px4_offboard_node import Px4OffboardNode


DEFAULT_DRONE_ID = "uav_live_01"
DRONE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{3,80}$")


class DroneIdentityError(ControlValidationError):
    """请求中的 drone_id 与当前一机一节点不匹配。"""


def receipt_key(drone_id: str, request_id: str) -> str:
    """持久化回执的复合命名空间；分隔符不允许出现在两个 ID 中。"""
    return f"{drone_id}|{request_id}"


def fleet_identity_from_context(configured_id: str, namespace: str,
                                control_run_dir: Path) -> str:
    """旧 B1 启动脚本未传 drone_id 时，按 px4_i 推导 v2 布局身份。"""
    if configured_id != DEFAULT_DRONE_ID:
        return configured_id
    match = re.fullmatch(r"/?px4_(\d+)/?", namespace or "")
    if not match:
        return configured_id
    instance = int(match.group(1))
    if (control_run_dir.parent.name != "control"
            or control_run_dir.name != f"px4_{instance}" or instance > 7):
        return configured_id
    return f"uav_v2_{instance + 1:02d}"


def fleet_run_id_from_context(control_run_dir: Path) -> Optional[str]:
    """/run/control/px4_i 属于 /run；旧单机 /run 目录不做此推导。"""
    if control_run_dir.parent.name == "control" and re.fullmatch(
            r"px4_\d+", control_run_dir.name):
        return control_run_dir.parent.parent.name
    return None


class _ReceiptMap(dict):
    """内部使用复合键，同时让旧的单机测试/工具可按裸 request_id 读取。"""

    def __init__(self, drone_id: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.drone_id = drone_id

    def _canonical(self, key):
        if isinstance(key, str) and "|" not in key:
            return receipt_key(self.drone_id, key)
        return key

    def __getitem__(self, key):
        try:
            return super().__getitem__(key)
        except KeyError:
            canonical = self._canonical(key)
            if canonical != key:
                return super().__getitem__(canonical)
            raise

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key):
        return super().__contains__(key) or (
            self._canonical(key) != key and super().__contains__(self._canonical(key))
        )


class FlightControlNode(Px4OffboardNode):
    drone_id = DEFAULT_DRONE_ID

    @property
    def run_id(self) -> str:
        return self.__dict__.get("_run_id") or self.run_dir.name

    @run_id.setter
    def run_id(self, value: str) -> None:
        self._run_id = value

    def __init__(self) -> None:
        # 基类要求一个合法文件；auto_start 始终 false，开始请求成功后才替换
        # 控制器并激活。示例航点在 WAIT_ODOM 中不会产生任何指令。
        super().__init__()
        self.declare_parameter("drone_id", "uav_live_01")
        self.declare_parameter("control_port", 8790)
        self.declare_parameter("control_token_file", "")
        self.declare_parameter("control_run_dir", "")
        self.declare_parameter("control_run_id", "")
        self.declare_parameter("control_session_file", "")
        self.declare_parameter("orchard_manifest_file", "")
        self.declare_parameter("orchard_mission_file", "")
        self.declare_parameter("collision_trees_csv", "")
        self.declare_parameter("collision_safety_margin_m", 1.0)
        self.collision_guard = None
        self.collision_lock_rtl = False
        self.collision_last_evaluation = None
        self._last_collision_world = None
        self._last_collision_check_monotonic = 0.0
        collision_csv = str(self.get_parameter("collision_trees_csv").value)
        if collision_csv:
            self.collision_guard = CollisionGuard.from_csv(
                Path(collision_csv),
                CollisionConfig(safety_margin=float(
                    self.get_parameter("collision_safety_margin_m").value)),
            )
        self.orchard_mission_start = None
        self.orchard_mission_id = None
        self.orchard_mission_sha256 = None
        self.orchard_world_home_z = None
        mission_file = str(self.get_parameter("orchard_mission_file").value)
        if mission_file:
            mission_path = Path(mission_file)
            approved = json.loads(mission_path.read_text(encoding="utf-8"))
            allowed_mission_ids = {
                "ORCHARD_SITE03_ROAD_LOOP_V1",
                "ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE",
                "ORCHARD_SITE03_ROAD_LOOP_V3_DOCKS",
            }
            if (not approved.get("validated")
                    or approved.get("id") not in allowed_mission_ids):
                raise RuntimeError("果园任务未通过校验或 mission id 不在显式白名单，拒绝启动控制网关")
            if approved.get("clearance", {}).get("conflict_count") != 0:
                raise RuntimeError("果园任务仍有净空冲突，拒绝启动控制网关")
            self.orchard_mission_start = approved["start_request"]
            self.orchard_mission_id = approved["id"]
            self.orchard_mission_sha256 = hashlib.sha256(
                mission_path.read_bytes()
            ).hexdigest()
            self.orchard_world_home_z = approved.get("home_site", {}).get("z")
        self.orchard_manifest = None
        manifest_file = str(self.get_parameter("orchard_manifest_file").value)
        if manifest_file and self.orchard_mission_start is None:
            raise RuntimeError("加载果园 manifest 时必须同时指定已批准的 orchard_mission_file")
        if manifest_file:
            manifest = json.loads(Path(manifest_file).read_text(encoding="utf-8"))
            self.orchard_manifest = {
                "schema": manifest.get("schema"),
                "world_name": manifest.get("world_name"),
                "dynamic_site": manifest.get("dynamic_site"),
                "home_site": manifest.get("home_site"),
                "coordinate_frames": manifest.get("coordinate_frames"),
                "synthetic": True,
                "georeferenced": False,
                "mission_id": self.orchard_mission_id,
                "mission_sha256": self.orchard_mission_sha256,
            }
        configured_drone_id = str(self.get_parameter("drone_id").value).strip()
        self.drone_id = configured_drone_id
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{3,80}", self.drone_id):
            raise RuntimeError("drone_id 需为 3~80 位字母、数字、点、下划线、冒号或连字符")
        self.control_port = int(self.get_parameter("control_port").value)
        token_file = str(self.get_parameter("control_token_file").value)
        if not token_file:
            raise RuntimeError("control_token_file 不能为空")
        self.token = Path(token_file).read_text(encoding="utf-8").strip()
        if len(self.token) < 32:
            raise RuntimeError("控制 Token 长度不足")
        run_dir = str(self.get_parameter("control_run_dir").value)
        if not run_dir:
            raise RuntimeError("control_run_dir 不能为空")
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.drone_id = fleet_identity_from_context(
            self.drone_id, self.get_namespace(), self.run_dir)
        explicit_run_id = str(self.get_parameter("control_run_id").value).strip()
        self.run_id = explicit_run_id or fleet_run_id_from_context(self.run_dir) \
            or self.run_dir.name
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", self.run_id):
            raise RuntimeError("control_run_id 格式不合法")
        self.session_file = str(self.get_parameter("control_session_file").value)
        self.audit_path = self.run_dir / "control_audit.jsonl"
        self.status_path = self.run_dir / "status.jsonl"
        self.event_path = self.run_dir / "flight_events.jsonl"
        self.tick_metrics_path = self.run_dir / "tick_metrics.jsonl"

        self._preflight: Optional[bool] = None
        self._velocity = (math.nan, math.nan, math.nan)
        self._reset_counter: Optional[int] = None
        self._recent_positions = deque(maxlen=1200)
        self._last_odom_sample: Optional[tuple[float, tuple, int]] = None
        self._localization_fault = ""
        self._localization_fault_at: Optional[float] = None
        self._max_observed_position_jump_m = 0.0
        self._commands: queue.Queue = queue.Queue(maxsize=32)
        self._seen_requests: Dict[str, Dict[str, Any]] = {}
        self._seen_lock = threading.RLock()
        self._idempotency_path = self.run_dir / "command_receipts.json"
        self._load_receipts()
        self._control_active = False
        self._mission_started = False
        self._mission_locked = False
        self._emergency_rtl = False
        self._started_monotonic = time.monotonic()
        self._last_status_write = 0.0
        self.status_write_interval_s = 0.25
        self._last_status_monotonic: Optional[float] = None
        self._last_landed_monotonic: Optional[float] = None
        self._committed_home: Optional[tuple] = None
        self._status_stale_rtl = False
        self._status_stale_recovery_audited = False
        self._status_stale_prearm = False
        self._last_stale_rtl_publish = -1e9
        self._last_state = ""
        self._last_event = ""
        self._tick_count = 0
        self._setpoint_count = 0
        self._last_metrics_monotonic = time.monotonic()
        self._last_metrics_tick = 0
        self._last_metrics_setpoint = 0
        self._shutdown_requested = False
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._http_thread: Optional[threading.Thread] = None
        self._write_lock = threading.RLock()
        self._state_lock = threading.RLock()
        self.get_logger().warning("FlightControlNode 仅允许空场景 PX4 SITL；无真机/HITL 模式")

    # ---------- ROS 状态回调（仍由 executor 串行调用） ----------
    def _on_status(self, msg: VehicleStatus) -> None:
        with self._state_lock:
            super()._on_status(msg)
            self._preflight = bool(getattr(msg, "pre_flight_checks_pass", False))
            self._last_status_monotonic = self._now_monotonic()

    def _on_land_detected(self, msg) -> None:
        with self._state_lock:
            super()._on_land_detected(msg)
            self._last_landed_monotonic = self._now_monotonic()

    def _status_fresh(self, now: float) -> bool:
        return self._last_status_monotonic is not None and \
            now - self._last_status_monotonic <= 3.0

    def _landed_fresh(self, now: float) -> bool:
        return self._last_landed_monotonic is not None and \
            now - self._last_landed_monotonic <= 3.0

    def _on_odometry(self, msg) -> None:
        with self._state_lock:
            super()._on_odometry(msg)
            if self._last_position is not None:
                self._reset_counter = int(getattr(msg, "reset_counter", 0))
                velocity = tuple(float(v) for v in msg.velocity[:3])
                if len(velocity) == 3 and all(math.isfinite(v) for v in velocity):
                    self._velocity = velocity
                now_mono = self._now_monotonic()
                previous = self._last_odom_sample
                if previous is not None and self._control_active and self._armed:
                    elapsed = max(1e-3, min(1.0, now_mono - previous[0]))
                    previous_position = previous[1]
                    jump = math.sqrt(sum((a - b) ** 2 for a, b in zip(
                        self._last_position, previous_position)))
                    self._max_observed_position_jump_m = max(
                        self._max_observed_position_jump_m, jump)
                    # 正常飞行速度远低于 12 m/s。允许 8 m 的单帧门限以覆盖
                    # 大时间间隔后的首帧；超过 15 m/s 或明显瞬移必须锁存。
                    fault = position_jump_fault(previous_position, self._last_position, elapsed)
                    if self._localization_fault == "" and fault:
                        self._localization_fault = fault
                        self._localization_fault_at = now_mono
                        self.get_logger().error(self._localization_fault)
                        self.audit("system-localization-jump", "rtl", "locked",
                                   self._localization_fault)
                self._last_odom_sample = (
                    now_mono, tuple(self._last_position), self._reset_counter)
                self._recent_positions.append((
                    now_mono, tuple(self._last_position), self._reset_counter
                ))

    def _home_stable(self, now: float):
        with self._state_lock:
            return home_stability(self._recent_positions, self._velocity, now)

    def _preflight_snapshot(self, now: Optional[float] = None) -> PreflightSnapshot:
        now = self._now_monotonic() if now is None else now
        stable, _, _ = self._home_stable(now)
        return PreflightSnapshot(
            armed=self._armed,
            preflight_pass=self._preflight,
            failsafe=bool(self._failsafe),
            odom_fresh=self._odom_fresh(now),
            status_fresh=self._status_fresh(now),
            home_stable=stable,
            nav_state=self._nav_state,
        )

    def _load_receipts(self) -> None:
        try:
            rows = json.loads(self._idempotency_path.read_text(encoding="utf-8"))
            if isinstance(rows, dict):
                self._seen_requests = {
                    str(key): value for key, value in rows.items()
                    if isinstance(value, dict)
                }
        except (OSError, ValueError):
            self._seen_requests = {}
        # 旧版单机回执没有 drone_id/复合键；只迁移到当前节点命名空间。
        migrated = False
        normalized = _ReceiptMap(self.drone_id)
        for key, value in self._seen_requests.items():
            row = dict(value)
            if "|" in str(key):
                key_drone, key_request = str(key).split("|", 1)
                row.setdefault("drone_id", key_drone)
                row.setdefault("request_id", key_request)
                normalized[str(key)] = row
                continue
            request_id = str(row.get("request_id") or key)
            row.setdefault("drone_id", self.drone_id)
            row.setdefault("request_id", request_id)
            normalized[receipt_key(row["drone_id"], request_id)] = row
            migrated = True
        self._seen_requests = normalized
        # 上一进程留下的 ACCEPTED/PENDING 无法证明是否已入队或执行。
        # 本次启动的队列是空的，绝不能继续显示“会执行”或让同 ID 重入队。
        interrupted = False
        for receipt in self._seen_requests.values():
            if receipt.get("status") not in {"EXECUTED", "REJECTED", "ERROR",
                                              "UNKNOWN_INTERRUPTED"}:
                receipt["status"] = "UNKNOWN_INTERRUPTED"
                receipt["reason"] = "网关重启时命令尚未形成终态；是否执行未知，须核对 PX4 实际状态"
                receipt["interrupted_at"] = time.time()
                interrupted = True
        if interrupted or migrated:
            self._persist_receipts()

    def _persist_receipts(self) -> None:
        temp = self._idempotency_path.with_suffix(".tmp")
        temp.write_text(json.dumps(dict(self._seen_requests), ensure_ascii=False, indent=2),
                        encoding="utf-8")
        temp.replace(self._idempotency_path)

    def _update_receipt(self, request_id: str, **changes) -> None:
        with self._seen_lock:
            key = receipt_key(self.drone_id, request_id)
            receipt = self._seen_requests.setdefault(key, {})
            receipt.setdefault("drone_id", self.drone_id)
            receipt.update(changes)
            self._persist_receipts()

    # ---------- 命令入口与 ROS 线程执行 ----------
    def validate_drone_identity(self, payload: Dict[str, Any], *, required: bool = False) -> str:
        """一机一节点：缺省仅兼容旧本地入口；显式 ID 不符必须拒绝。"""
        supplied = payload.get("drone_id")
        if supplied is None or supplied == "":
            if required or self.drone_id != DEFAULT_DRONE_ID:
                raise DroneIdentityError("请求缺少 drone_id，拒绝路由到任何飞机")
            return self.drone_id
        if not isinstance(supplied, str) or not DRONE_ID_RE.fullmatch(supplied):
            raise DroneIdentityError("drone_id 格式不合法")
        if supplied != self.drone_id:
            raise DroneIdentityError(
                f"drone_id 不匹配：请求为 {supplied}，本节点为 {self.drone_id}；"
                "拒绝跨机命令/查询"
            )
        return supplied

    def get_receipt(self, request_id: str, drone_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        request_id = validate_request_id(request_id)
        payload = {"request_id": request_id, "drone_id": drone_id or self.drone_id}
        self.validate_drone_identity(payload, required=drone_id is not None)
        key = receipt_key(self.drone_id, request_id)
        with self._seen_lock:
            record = self._seen_requests.get(key)
            return dict(record) if isinstance(record, dict) else None

    def submit_command(self, action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        request_id = validate_request_id(payload.get("request_id"))
        self.validate_drone_identity(payload)
        if action not in CONTROL_ACTIONS:
            raise ControlValidationError("不支持的动作")
        key = receipt_key(self.drone_id, request_id)
        with self._seen_lock:
            previous = self._seen_requests.get(key)
            if previous:
                if previous.get("action") != action:
                    raise ControlConflict(
                        f"同一 request_id 已用于 {previous.get('action')}，禁止改为 {action}"
                    )
                if previous.get("status") == "UNKNOWN_INTERRUPTED":
                    self.audit(request_id, action, "rejected",
                               "网关重启后该命令结果未知；同 ID 不再执行，请先核对 PX4")
                    raise ControlConflict(
                        "该 request_id 在网关重启前未形成终态，是否执行未知；"
                        "禁止自动重放，请先核对 PX4 实际状态并人工决定是否使用新 request_id"
                    )
                result = dict(previous)
                result["idempotent_replay"] = True
                result["drone_id"] = self.drone_id
                self.audit(request_id, action, "idempotent_replay",
                           "重复 request_id 返回原处理结果，不再次入队或执行")
                return result
            # 在释放锁之前原子占位；两个同 ID 并发请求只有一个能入队。
            result = {"drone_id": self.drone_id, "request_id": request_id,
                      "request_key": key, "run_id": self.run_id,
                      "action": action, "status": "ACCEPTED_FOR_EXECUTION",
                      "accepted_at": time.time()}
            self._seen_requests[key] = result
            self._persist_receipts()
        try:
            self._commands.put_nowait({"action": action, "payload": payload,
                                       "request_id": request_id})
        except queue.Full as exc:
            reason = "控制队列已满，请稍后查询状态；不要重复起飞请求"
            self._update_receipt(request_id, status="REJECTED", reason=reason)
            self.audit(request_id, action, "rejected", reason)
            raise ControlConflict(reason) from exc
        self.audit(request_id, action, "accepted", "命令已进入 ROS 控制队列")
        return result

    def _process_commands(self, now: float) -> None:
        while True:
            try:
                item = self._commands.get_nowait()
            except queue.Empty:
                return
            action = item["action"]
            request_id = item["request_id"]
            try:
                detail = self._execute_command(action, item["payload"], now)
                self.audit(request_id, action, "executed", detail)
                self._update_receipt(request_id, status="EXECUTED", detail=detail)
            except (ControlValidationError, ControlConflict, MissionStateError) as exc:
                self.audit(request_id, action, "rejected", str(exc))
                self._update_receipt(request_id, status="REJECTED", reason=str(exc))
                self.get_logger().warning(f"控制命令 {request_id} 被拒绝：{exc}")
            except Exception as exc:
                self.audit(request_id, action, "error", f"{type(exc).__name__}: {exc}")
                self._update_receipt(request_id, status="ERROR", reason=str(exc))
                self.get_logger().error(f"控制命令 {request_id} 异常：{exc}")

    def _execute_command(self, action: str, payload: Dict[str, Any], now: float) -> str:
        if action == "start":
            if self._mission_started or self._mission_locked:
                raise ControlConflict("每个网关运行只允许启动一次任务；请重启 SITL/网关开始新架次")
            snapshot = self._preflight_snapshot(now)
            reasons = snapshot.rejection_reasons()
            stable, home, home_reason = self._home_stable(now)
            if not stable and home_reason:
                reasons.append(home_reason)
            if reasons:
                raise ControlConflict("；".join(reasons))
            validated = validate_start_request(payload, home)
            if self.orchard_mission_start is not None:
                approved = validate_start_request(self.orchard_mission_start, home)
                ensure_approved_start(validated, approved)
            pending_controller = MissionController(
                validated["waypoints"], validated["config"]
            )
            # 使用 preflight 中位 home，并直接进入 WARMUP；首次 tick 发送当前
            # 位置设定点，随后才请求 Offboard/Arm。先构造未发布的局部对象，
            # preflight 证据可靠落盘后才允许激活，避免“已起飞但无证据”。
            pending_controller.home = tuple(home)
            pending_controller.position = self._last_position
            pending_controller._change(MissionState.WARMUP, now)
            pending_controller.state_entered_s = now
            evidence = {
                "captured_at": time.time(), "mode": "SITL_ONLY",
                "drone_id": self.drone_id, "run_id": self.run_id,
                "home_ned": list(home), "preflight": asdict(snapshot),
                "request_id": payload.get("request_id"),
                "waypoints_ned": [w.as_tuple() for w in validated["waypoints"]],
                "waypoints": [asdict(w) for w in validated["waypoints"]],
                "config": validated["config"].__dict__,
                "approved_mission_id": getattr(self, "orchard_mission_id", None),
                "approved_mission_sha256": getattr(self, "orchard_mission_sha256", None),
            }
            preflight_path = self.run_dir / "preflight.json"
            temp_path = preflight_path.with_suffix(".json.tmp")
            with temp_path.open("w", encoding="utf-8") as handle:
                handle.write(json.dumps(evidence, ensure_ascii=False, indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            temp_path.replace(preflight_path)
            self.controller = pending_controller
            self._committed_home = tuple(home)
            self._control_active = True
            self._mission_started = True
            self._mission_locked = True
            self._last_event = ""
            return f"preflight 通过，home={home}，任务进入 WARMUP"

        if action == "pause":
            if not self._status_fresh(now):
                raise ControlConflict("VehicleStatus 不新鲜，不能暂停；请直接请求 RTL")
            step = self.controller.pause(now)
            self._record_mission_step(step, now)
            self._control_active = True
            return "已切换 PAUSED；定位与 failsafe 监控继续"

        if action == "resume":
            if getattr(self, "collision_lock_rtl", False):
                raise ControlConflict("碰撞保护已锁存 RTL，禁止恢复旧航点；请完成落地检查后重启架次")
            if self._status_stale_rtl or not self._status_fresh(now):
                raise ControlConflict("状态断流已锁存 RTL，禁止恢复旧航点")
            step = self.controller.resume(now)
            self._record_mission_step(step, now)
            self._control_active = True
            return "已恢复原航点，暂停时间不计入超时"

        if action == "rtl":
            # 即使定位失效/控制器未启动，也允许在可能飞行时直接请求 PX4 RTL。
            if self._armed is False and not self._control_active:
                raise ControlConflict("当前明确 disarmed 且无活动任务，无需 RTL")
            self._publish_rtl()
            self._emergency_rtl = True
            self._control_active = True
            if self.controller is not None and self.controller.state not in (
                MissionState.RTL, MissionState.COMPLETE, MissionState.FAILED
            ):
                step = self.controller.request_rtl(now, "操作员通过平台请求 RTL")
                self._record_mission_step(step, now)
            return "已请求 PX4 AUTO_RTL；必须等待 landed=true 且 armed=false"

        raise ControlValidationError("未知动作")

    def _record_mission_step(self, step, now: float) -> None:
        if not (step.changed or step.event):
            return
        event = {
            "monotonic_s": now, "wall_time": time.time(),
            "drone_id": self.drone_id, "run_id": self.run_id,
            "state": step.state.value, "previous": step.previous_state.value,
            "event": step.event, "message": step.message,
            "action": step.action, "index": self.controller.index,
        }
        self._append_jsonl(self.event_path, event)
        self._last_event = step.event
        if step.state.value != self._last_state:
            self.get_logger().info(
                f"实时任务状态 -> {step.state.value} {step.message}")
            self._last_state = step.state.value

    def _record_tick_metrics(self, now: float) -> None:
        elapsed = now - self._last_metrics_monotonic
        if elapsed < 1.0:
            return
        ticks = self._tick_count - self._last_metrics_tick
        setpoints = self._setpoint_count - self._last_metrics_setpoint
        self._append_jsonl(self.tick_metrics_path, {
            "monotonic_s": now, "wall_time": time.time(), "window_s": round(elapsed, 3),
            "tick_count": ticks, "tick_hz": round(ticks / elapsed, 3),
            "position_setpoint_count": setpoints,
            "position_setpoint_hz": round(setpoints / elapsed, 3),
            "mission_state": self.controller.state.value if self.controller is not None else None,
            "mqtt_dependency": False,
        })
        self._last_metrics_monotonic = now
        self._last_metrics_tick = self._tick_count
        self._last_metrics_setpoint = self._setpoint_count

    def _check_collision_protection(self, now: float) -> bool:
        """检查实际 odom 轨迹；返回本 tick 是否已转入 RTL。

        只在任务已启动且 odom 新鲜时运行。相邻样本构成的直线段按 <=0.25m
        子段评估，子段中点下界扣除 L/2。这里没有绕行、制动距离实测或地形/
        他机检测；触发后的动作是锁存 RTL，而不是宣称连续避障。
        """
        if self.collision_guard is None or self.controller is None:
            return False
        if not self._mission_started or self._committed_home is None:
            return False
        if self.controller.state in (MissionState.COMPLETE, MissionState.FAILED):
            return False
        if now - self._last_collision_check_monotonic < 0.20:
            return False
        self._last_collision_check_monotonic = now
        if not self._odom_fresh(now) or self._last_position is None:
            return False
        try:
            current = world_point_from_ned(
                self._last_position, self._committed_home,
                {**self.orchard_manifest["home_site"],
                 "z": (self.orchard_manifest["home_site"]["z"]
                       if getattr(self, "orchard_world_home_z", None) is None
                       else self.orchard_world_home_z)})
            previous = self._last_collision_world
            self._last_collision_world = current
            if previous is None:
                result = self.collision_guard.evaluate_position(current)
                summary = {
                    "safety_alert_child_count": int(result["safety_envelope_possible"]),
                    "minimum_surface_distance_m": result["surface_distance_m"],
                    "minimum_tree": self.collision_guard._nearest_payload(result),
                }
            else:
                assessment = self.collision_guard.assess_path(
                    [previous, current], include_series=False,
                    segment_prefix="actual_odom")
                summary = assessment["summary"]
            self.collision_last_evaluation = {
                "monotonic_s": now, "xyz": list(current),
                "summary": summary,
                "mode": "ACTUAL_ODOM_CONSERVATIVE_SEGMENT_TREE_ONLY",
            }
            alerts = int(summary.get("safety_alert_child_count") or 0)
            if alerts == 0 or self.controller.state == MissionState.RTL:
                return False
            nearest = summary.get("minimum_tree") or {}
            reason = (
                f"连续碰撞包络告警：{alerts} 个子段，最近树 {nearest.get('tree_id')}，"
                f"表面距离 {nearest.get('surface_distance_m')} m；锁存 RTL，禁止 resume"
            )
            self.collision_lock_rtl = True
            step = self.controller.request_rtl(now, reason)
            self._record_mission_step(step, now)
            self.audit("system-collision-guard", "rtl", "executed", reason)
            self._publish_rtl()
            self._last_stale_rtl_publish = now
            return True
        except Exception as exc:
            # 坐标/环境数据异常不能静默继续沿旧航线；按失效安全请求 RTL。
            reason = f"碰撞保护数据/坐标异常：{type(exc).__name__}: {exc}"
            self.collision_last_evaluation = {"monotonic_s": now, "error": reason}
            self.collision_lock_rtl = True
            if self.controller.state not in (MissionState.RTL, MissionState.COMPLETE,
                                             MissionState.FAILED):
                step = self.controller.request_rtl(now, reason)
                self._record_mission_step(step, now)
                self.audit("system-collision-guard", "rtl", "error", reason)
                self._publish_rtl()
                return True
            return False

    # ---------- 10 Hz 控制循环 ----------
    def _tick(self) -> None:
        now = self._now_monotonic()
        self._tick_count += 1
        self._process_commands(now)
        if self._control_active and not self._status_fresh(now):
            # 状态断流时旧 nav_state/failsafe/armed 不可信。必须把控制器
            # 锁存为 RTL；即使状态恢复且仍报告 OFFBOARD，也不能回到旧航点。
            if not self._status_stale_rtl:
                self.get_logger().error("VehicleStatus 断流超过 3 s，停止任务设定点并请求 RTL")
                self._status_stale_rtl = True
                self._status_stale_recovery_audited = False
                self._status_stale_prearm = self.controller is not None \
                    and not self.controller.has_armed and self._armed is False
                if self.controller is not None and self.controller.state not in (
                    MissionState.RTL, MissionState.COMPLETE, MissionState.FAILED
                ):
                    self.controller.request_rtl(now, "VehicleStatus 断流，锁存 RTL")
                self.audit("system-status-stale", "rtl", "executed",
                           "VehicleStatus >3s；控制器锁存 RTL，禁止恢复旧航点")
            if now - self._last_stale_rtl_publish >= 2.0:
                self._last_stale_rtl_publish = now
                self._publish_rtl()
            self._record_tick_metrics(now)
            self._write_status(now)
            return
        if not self._control_active:
            self._record_tick_metrics(now)
            self._write_status(now)
            return
        if self.collision_lock_rtl:
            if self.controller.state != MissionState.RTL:
                self.controller.request_rtl(now, "碰撞保护锁存：仅允许 RTL/落地，禁止恢复航点")
            if now - self._last_stale_rtl_publish >= 2.0:
                self._last_stale_rtl_publish = now
                self._publish_rtl()
            confirmed_on_ground = (self._armed is False and self._landed is True
                                   and self._landed_fresh(now)
                                   and self.controller.has_armed)
            if confirmed_on_ground:
                self.controller._change(MissionState.COMPLETE, now)
                self._control_active = False
                self.audit("system-collision-guard-landed", "rtl", "completed",
                           "碰撞保护 RTL 后确认 landed=true 且 armed=false")
            self._record_tick_metrics(now)
            self._write_status(now)
            return
        if self._check_collision_protection(now):
            self._record_tick_metrics(now)
            self._write_status(now)
            return
        if self._localization_fault:
            if self.controller is not None and self.controller.state not in (
                    MissionState.RTL, MissionState.COMPLETE, MissionState.FAILED):
                self.controller.request_rtl(now, self._localization_fault)
            if now - self._last_stale_rtl_publish >= 2.0:
                self._last_stale_rtl_publish = now
                self._publish_rtl()
            if self._armed is False and self._landed is True and self._landed_fresh(now):
                if self.controller is not None:
                    self.controller._change(MissionState.FAILED, now)
                    self.controller._last_failure = self._localization_fault
                self._control_active = False
                self.audit("system-localization-jump-landed", "rtl", "failed",
                           self._localization_fault)
            self._record_tick_metrics(now)
            self._write_status(now)
            return
        if self._status_stale_rtl:
            if not self._status_stale_recovery_audited:
                self._status_stale_recovery_audited = True
                self.audit("system-status-stale-recovered", "rtl", "locked",
                           "VehicleStatus 已恢复；断流锁存仍有效，仅处理 RTL/落地确认")
            if self.controller.state != MissionState.RTL:
                # 防御未来新增状态或外部修改：恢复帧本身不得解除锁存。
                self.controller.request_rtl(
                    now, "VehicleStatus 断流锁存：状态恢复后仍禁止旧任务"
                )
            confirmed_on_ground = self._armed is False and self._landed is True \
                and self._landed_fresh(now)
            if confirmed_on_ground and (self.controller.has_armed or self._status_stale_prearm):
                if not self.controller.has_armed:
                    self.controller._last_failure = "起飞前状态断流；恢复后确认 disarmed/landed，终止本次启动"
                    self.controller._change(MissionState.FAILED, now)
                    self.audit("system-status-stale-prearm-abort", "start", "rejected",
                              self.controller.failure_reason)
                else:
                    self.controller._change(MissionState.COMPLETE, now)
                self.controller._post_mission_hover = False
                self._control_active = False
                self.audit("system-status-stale-landed", "rtl", "completed",
                           "断流锁存 RTL 后确认 landed=true 且 armed=false")
                self._write_status(now)
                return
            if self._nav_state != 5 and (
                now - self.controller._last_command_s.get("rtl", -1e9)
                >= self.controller.config.command_retry_s
            ):
                self.controller._last_command_s["rtl"] = now
                self._publish_rtl()
            self._record_tick_metrics(now)
            self._write_status(now)
            return
        try:
            step = self.controller.tick(
                now,
                self._last_position,
                odom_valid=self._odom_fresh(now),
                armed=self._armed,
                nav_state=self._nav_state,
                failsafe=bool(self._failsafe),
                landed=self._landed if self._landed_fresh(now) else None,
            )
        except Exception as exc:
            self.get_logger().error(f"实时控制 tick 异常，请求 RTL：{exc}")
            try:
                self._publish_rtl()
            finally:
                self._control_active = False
                self._emergency_rtl = True
            self._record_tick_metrics(now)
            self._write_status(now)
            return

        self._record_mission_step(step, now)
        if step.wants_position_stream and step.setpoint is not None:
            self._publish_offboard_mode()
            self._publish_setpoint(step.setpoint)
            self._setpoint_count += 1
        if step.action == "request_offboard":
            self._request_offboard()
        elif step.action == "arm":
            self._arm()
        elif step.action == "rtl":
            self._publish_rtl()
        if step.state in (MissionState.COMPLETE, MissionState.FAILED):
            # COMPLETE 且已落地/disarm 后停止 tick 中的设定点；FAILED 也不再
            # 继续任务。RTL 状态仍由控制器处理重发，不能提前关闭。
            self._control_active = False
        self._record_tick_metrics(now)
        self._write_status(now)

    # ---------- 状态、审计与 HTTP ----------
    def status_payload(self) -> Dict[str, Any]:
        now = self._now_monotonic()
        with self._state_lock:
            armed = self._armed
            nav_state = self._nav_state
            failsafe = self._failsafe
            landed = self._landed
            preflight = self._preflight
            position = list(self._last_position) if self._last_position is not None else None
            velocity = [v if math.isfinite(v) else None for v in self._velocity]
            odom_time = self._last_odom_monotonic
        fresh = self._odom_fresh(now)
        age = None if odom_time is None else round(now - odom_time, 3)
        stable, home, home_reason = self._home_stable(now)
        progress = self.controller.progress if self.controller is not None else {}
        yaw_ned = None
        q = getattr(self, "_last_attitude_q_wxyz", None)
        if q is not None:
            qw, qx, qy, qz = q
            siny_cosp = 2.0 * (qw * qz + qx * qy)
            cosy_cosp = 1.0 - 2.0 * (qy * qy + qz * qz)
            yaw_ned = math.atan2(siny_cosp, cosy_cosp)
        scene = None
        home_for_scene = self._committed_home or home
        if self.orchard_manifest and position is not None and home_for_scene is not None:
            try:
                scene = scene_pose(
                    position, home_for_scene, self.orchard_manifest["home_site"], yaw_ned,
                    world_home_z=getattr(self, "orchard_world_home_z", None),
                )
                scene["mission_id"] = self.orchard_manifest["mission_id"]
            except (TypeError, ValueError, KeyError):
                scene = None
        return {
            "schema": "mango-live-flight-v1",
            "mode": "SITL_ONLY",
            "drone_id": self.drone_id,
            "run_id": self.run_id,
            "connected": True,
            "gateway_uptime_s": round(now - self._started_monotonic, 1),
            "odom_fresh": fresh,
            "odom_age_s": age,
            "status_fresh": self._status_fresh(now),
            "status_age_s": None if self._last_status_monotonic is None else round(now - self._last_status_monotonic, 3),
            "landed_age_s": None if self._last_landed_monotonic is None else round(now - self._last_landed_monotonic, 3),
            "telemetry_fresh": fresh and self._status_fresh(now),
            "armed": armed,
            "nav_state": nav_state,
            "nav_state_name": flight_status_from_nav_state(nav_state),
            "failsafe": failsafe,
            "landed": landed,
            "preflight_pass": preflight,
            "home_stable": stable,
            "home_stable_reason": "" if stable else home_reason,
            "home_ned": list(self._committed_home or home) if (self._committed_home or home) is not None else None,
            "position_ned": position,
            "velocity_ned": velocity,
            "odom_seq": int(getattr(self, "_odom_seq", 0)),
            "yaw_ned_rad": yaw_ned,
            "scene_pose": scene,
            "orchard": self.orchard_manifest,
            "mission_id": self.orchard_manifest.get("mission_id") if self.orchard_manifest else None,
            "collision_guard_enabled": getattr(self, "collision_guard", None) is not None,
            "collision_lock_rtl": getattr(self, "collision_lock_rtl", False),
            "collision_last_evaluation": getattr(self, "collision_last_evaluation", None),
            "mission_active": self._control_active,
            "mission_started": self._mission_started,
            "emergency_rtl": self._emergency_rtl,
            "localization_fault": self._localization_fault or None,
            "max_observed_position_jump_m": round(self._max_observed_position_jump_m, 3),
            **progress,
            "server_time": time.time(),
        }

    def _write_status(self, now: float) -> None:
        if now - self._last_status_write < self.status_write_interval_s:
            return
        self._last_status_write = now
        payload = self.status_payload()
        self._append_jsonl(self.status_path, payload)
        if self.session_file:
            target = Path(self.session_file)
            temp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                # /mnt/d 上的 Windows 读者可能短暂持有目标文件；固定 .tmp
                # 还会让多个写入者互相覆盖。唯一临时名 + 短重试避免误报。
                last_error = None
                for attempt in range(5):
                    try:
                        temp.replace(target)
                        last_error = None
                        break
                    except PermissionError as exc:
                        last_error = exc
                        if attempt < 4:
                            time.sleep(0.05 * (attempt + 1))
                if last_error is not None:
                    raise last_error
            except OSError as exc:
                self.get_logger().warning(f"无法写 session 状态：{exc}")
            finally:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass

    def _append_jsonl(self, path: Path, value: Dict[str, Any]) -> None:
        with self._write_lock:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")

    def audit(self, request_id: str, action: str, decision: str, detail: str) -> None:
        self._append_jsonl(self.audit_path, {
            "time": time.time(), "drone_id": self.drone_id,
            "run_id": self.run_id, "request_id": request_id,
            "request_key": receipt_key(self.drone_id, request_id)
                           if request_id != "unavailable" else None,
            "action": action, "decision": decision, "detail": detail,
            "actor": "local-demo", "mode": "SITL_ONLY",
        })

    def start_http(self) -> None:
        node = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "MangoFlightControl/0.1"

            def log_message(self, fmt, *args):
                # 不记录请求头、URL query 或请求体。
                node.get_logger().info(f"control_http {self.command} {urlparse(self.path).path}")

            def respond(self, status: int, payload: Dict[str, Any]):
                body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def request_ref(self) -> str:
                try:
                    return validate_request_id(self.headers.get("X-Request-ID", ""))
                except ControlValidationError:
                    return "unavailable"

            def authenticated(self) -> bool:
                supplied = self.headers.get("X-Control-Token", "")
                if not supplied or not hmac.compare_digest(supplied, node.token):
                    self.close_connection = True
                    node.audit(self.request_ref(), "http", "rejected", "Token 缺失或错误")
                    self.respond(401, {"error": "控制 Token 无效"})
                    return False
                if self.headers.get("Origin"):
                    self.close_connection = True
                    node.audit(self.request_ref(), "http_origin", "rejected",
                               "控制接口不接受浏览器跨域 Origin")
                    self.respond(403, {"error": "控制接口不接受浏览器跨域 Origin"})
                    return False
                return True

            def do_GET(self):
                path = urlparse(self.path).path
                if path == "/health":
                    return self.respond(200, {"ok": True, "mode": "SITL_ONLY"})
                if not self.authenticated():
                    return
                if path == "/v1/status":
                    return self.respond(200, node.status_payload())
                if path.startswith("/v1/requests/"):
                    request_id = path.rsplit("/", 1)[-1]
                    query = parse_qs(urlparse(self.path).query)
                    requested_drone = query.get("drone_id", [None])[0]
                    try:
                        record = node.get_receipt(request_id, requested_drone)
                    except ControlValidationError as exc:
                        node.audit(request_id, "request_query", "rejected", str(exc)[:300])
                        return self.respond(400, {"error": str(exc)})
                    if not record:
                        return self.respond(404, {"error": "未知 request_id"})
                    return self.respond(200, record)
                return self.respond(404, {"error": "not found"})

            def do_POST(self):
                path = urlparse(self.path).path
                if not self.authenticated():
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > 65536:
                        raise ControlValidationError("请求体需为 1~65536 字节")
                    raw = self.rfile.read(length)
                    payload = json.loads(raw.decode("utf-8"))
                    if not isinstance(payload, dict):
                        raise ControlValidationError("JSON 顶层必须是对象")
                    validate_timestamp(payload.get("timestamp"))
                    request_id = validate_request_id(payload.get("request_id"))
                    if path != "/v1/commands":
                        return self.respond(404, {"error": "not found"})
                    action = payload.get("action")
                    if action not in CONTROL_ACTIONS:
                        raise ControlValidationError("action 必须为 start/pause/resume/rtl")
                    result = node.submit_command(action, payload)
                    # 短暂等待 ROS 线程给出参数/状态转换结果，避免把“已入队”
                    # 误报为“已执行”。Arm/飞行本身仍由状态接口持续跟踪。
                    deadline = time.monotonic() + 0.65
                    while time.monotonic() < deadline:
                        with node._seen_lock:
                            current = dict(node._seen_requests.get(request_id, {}))
                        if current.get("status") in {"EXECUTED", "REJECTED", "ERROR"}:
                            result = current
                            break
                        time.sleep(0.03)
                    if result.get("status") in {"REJECTED", "UNKNOWN_INTERRUPTED"}:
                        return self.respond(409, {
                            "error": result.get("reason", "命令被拒绝或结果未知"), **result,
                        })
                    if result.get("status") == "ERROR":
                        return self.respond(500, {
                            "error": result.get("reason", "命令执行异常"), **result,
                        })
                    return self.respond(202, result)
                except AuthenticationError as exc:
                    request_id = "unavailable"
                    try:
                        if isinstance(payload, dict):
                            request_id = validate_request_id(payload.get("request_id"))
                    except (ControlValidationError, NameError, UnboundLocalError):
                        pass
                    node.audit(request_id, "post", "rejected", f"认证/时间戳失败：{exc}"[:300])
                    return self.respond(401, {"error": str(exc)})
                except (ControlValidationError, json.JSONDecodeError, ValueError) as exc:
                    request_id = "unavailable"
                    try:
                        if isinstance(payload, dict):
                            request_id = validate_request_id(payload.get("request_id"))
                    except (ControlValidationError, NameError, UnboundLocalError):
                        pass
                    node.audit(request_id, "post", "rejected", str(exc)[:300])
                    return self.respond(400, {"error": str(exc)})
                except ControlConflict as exc:
                    # submit_command 的同步冲突（异 action/队列满）已自行审计；
                    # 异步状态冲突由 _process_commands 记录并由回执返回 409。
                    request_id = "unavailable"
                    try:
                        if isinstance(payload, dict):
                            request_id = validate_request_id(payload.get("request_id"))
                    except (ControlValidationError, NameError, UnboundLocalError):
                        pass
                    with node._seen_lock:
                        receipt = node._seen_requests.get(request_id, {})
                    if receipt.get("reason") != str(exc):
                        node.audit(request_id, action if 'action' in locals() else "post",
                                   "rejected", str(exc)[:300])
                    return self.respond(409, {"error": str(exc)})

        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.control_port), Handler)
        self._httpd.daemon_threads = True
        self._http_thread = threading.Thread(target=self._httpd.serve_forever,
                                             name="control-http", daemon=True)
        self._http_thread.start()
        self.get_logger().info(f"控制 HTTP 仅监听 127.0.0.1:{self.control_port}")

    def shutdown(self) -> None:
        if self._shutdown_requested:
            return
        self._shutdown_requested = True
        if self._armed is True or self._control_active:
            try:
                self._publish_rtl()
                self.get_logger().error("网关退出前已尽力请求 RTL；PX4 Offboard 丢失保护仍须有效")
            except Exception:
                pass
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()


def main(args=None) -> int:
    rclpy.init(args=args)
    node: Optional[FlightControlNode] = None

    def stop_handler(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_handler)
    try:
        node = FlightControlNode()
        node.start_http()
        rclpy.spin(node)
    except KeyboardInterrupt:
        print("flight control stopping")
    finally:
        if node is not None:
            node.shutdown()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
