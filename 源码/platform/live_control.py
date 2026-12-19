#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 平台到 WSL SITL 控制网关的受认证代理。

Token 只由本模块从本机 runtime 文件读取，不进入前端、命令行参数或审计。
POST 不自动重试；超时返回 request_id，由前端/操作员查询真实处理结果。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid
from urllib.parse import quote

PLATFORM_DIR = Path(__file__).resolve().parent
SOURCE_DIR = PLATFORM_DIR.parent
RUNTIME_DIR = PLATFORM_DIR / "runtime"
# 果园运行的审计/回执写入自己的 run 目录；旧空场景仍使用 live_control。
RESULTS_DIR = SOURCE_DIR / "results" / "orchard_live"
LEGACY_RESULTS_DIR = SOURCE_DIR / "results" / "live_control"
ORCHARD_DIR = SOURCE_DIR / "scene" / "showcase" / "sculta_orchard_trial"
ORCHARD_MISSION_PATH = ORCHARD_DIR / "orchard_mission.json"
ORCHARD_MISSION_V2_PATH = ORCHARD_DIR / "orchard_mission_v2.json"
ORCHARD_MISSION_V3_PATH = ORCHARD_DIR / "orchard_mission_v3.json"
# 服务端显式白名单：网页/请求只能选择 ID，不能指定任意文件或航点。
ORCHARD_MISSION_REGISTRY = {
    "ORCHARD_SITE03_ROAD_LOOP_V1": ORCHARD_MISSION_PATH,
    "ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE": ORCHARD_MISSION_V2_PATH,
    "ORCHARD_SITE03_ROAD_LOOP_V3_DOCKS": ORCHARD_MISSION_V3_PATH,
}
ORCHARD_MANIFEST_PATH = ORCHARD_DIR / "live_orchard_manifest.json"
ORCHARD_RUNTIME_PATH = RUNTIME_DIR / "orchard_live_session.json"
FLEET_SESSION_PATH = RUNTIME_DIR / "orchard_fleet_session.json"
FLEET_RUN_ROOT = RESULTS_DIR / "fleet_runs"
FLEET_LATEST_PATH = RESULTS_DIR / "latest_fleet_run_id"
DEFAULT_DRONE_ID = "uav_live_01"
DRONE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{3,80}$")
FLEET_STATUS_MAX_AGE_S = 3.0
_fleet_cache_lock = threading.RLock()
_fleet_status_cache: dict[str, dict] = {}
_wsl_request_win = SOURCE_DIR / "scripts" / "live" / "wsl_http_request.py"
# wsl.exe 不会自动转换作为 Linux argv 传入的 Windows 绝对路径。
_wsl_request_path = Path(_wsl_request_win)
_wsl_request_text = str(_wsl_request_path)
if re.match(r"^[A-Za-z]:[\\/]", _wsl_request_text):
    _drive = _wsl_request_text[0].lower()
    _relative = _wsl_request_text[3:].replace("\\", "/")
    WSL_REQUEST = f"/mnt/{_drive}/{_relative}"
else:
    WSL_REQUEST = _wsl_request_path.as_posix()
TOKEN_PATH = RUNTIME_DIR / "control_token"
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,100}$")
CONFIRMATIONS = {
    "start": "CONFIRM_SITL_TAKEOFF",
    "pause": "CONFIRM_PAUSE",
    "resume": "CONFIRM_RESUME",
    "rtl": "CONFIRM_RTL",
}


class LiveControlError(RuntimeError):
    def __init__(self, message: str, status: int = 502, request_id: str | None = None,
                 drone_id: str | None = None, body: dict | None = None):
        super().__init__(message)
        self.status = status
        self.request_id = request_id
        self.drone_id = drone_id
        self.body = body or {}


def orchard_mission(mission_id: str | None = None) -> dict:
    selected_id = mission_id or "ORCHARD_SITE03_ROAD_LOOP_V1"
    mission_path = ORCHARD_MISSION_REGISTRY.get(selected_id)
    if mission_path is None:
        return {"available": False, "error": "未知或未批准的果园 mission_id",
                "mission": None, "manifest": None,
                "allowed_mission_ids": sorted(ORCHARD_MISSION_REGISTRY)}
    try:
        mission = json.loads(mission_path.read_text(encoding="utf-8"))
        manifest = json.loads(ORCHARD_MANIFEST_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"available": False, "mission": None, "manifest": None}
    except (OSError, ValueError) as exc:
        return {"available": False, "error": f"果园任务清单不可读：{exc}",
                "mission": None, "manifest": None}
    available = (bool(mission.get("validated"))
                 and mission.get("id") == selected_id
                 and not mission.get("clearance", {}).get("conflict_count"))
    return {
        "available": available,
        "mission": {
            "id": mission.get("id"),
            "label": mission.get("summary", {}).get("label"),
            "summary": mission.get("summary"),
            "notice": mission.get("notice"),
            "synthetic": True,
            "georeferenced": False,
            "waypoints_local": mission.get("waypoints_local", []),
            "home_site": mission.get("home_site"),
            "baseline": mission.get("baseline"),
            "acceptance_scope": mission.get("acceptance_scope"),
            "scene_binding": mission.get("scene_binding"),
            "clearance": {
                "conflict_count": mission.get("clearance", {}).get("conflict_count"),
                "segment_sample_count": mission.get("clearance", {}).get("segment_sample_count"),
                "continuous_tree_guard": mission.get("clearance", {}).get(
                    "continuous_tree_guard", {}
                ).get("result"),
            },
        } if available else None,
        "allowed_mission_ids": sorted(ORCHARD_MISSION_REGISTRY),
        "manifest": {
            "schema": manifest.get("schema"),
            "world_name": manifest.get("world_name"),
            "home_site": manifest.get("home_site"),
            "sites": manifest.get("sites"),
            "coordinate_frames": manifest.get("coordinate_frames"),
            "trees": manifest.get("trees"),
            "web": manifest.get("web"),
            "synthetic": True,
            "georeferenced": False,
        },
    }


def orchard_runtime_active() -> bool:
    try:
        value = json.loads(ORCHARD_RUNTIME_PATH.read_text(encoding="utf-8"))
        if value.get("world_name") != "mango_orchard_live":
            return False
        return time.time() - float(value.get("started_epoch", 0)) < 86400
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def _gateway_allows_empty_world_start(control_port: int = 8790) -> bool:
    """启动前确认当前网关身份；标记丢失/无法查询时 fail closed。"""
    options = {"timeout": 3}
    if control_port != 8790:
        options["control_port"] = control_port
    try:
        current = _run_wsl("GET", "/v1/status", **options)
    except LiveControlError as exc:
        raise LiveControlError(
            "无法确认当前 SITL 网关是空场景还是果园，已拒绝自定义启动；请先恢复状态通道", 503
        ) from exc
    if "orchard" not in current:
        raise LiveControlError("控制网关未报告场景身份，已拒绝自定义航点启动", 503)
    if current.get("orchard"):
        raise LiveControlError("果园运行必须指定已校验的 mission_id，不接受自定义航点", 400)
    return True


def prepared_start_payload(body: dict, control_port: int = 8790) -> dict:
    """网页只给 mission_id；实际航点从本机批准文件读取。"""
    if body.get("action") != "start":
        return body
    if not body.get("mission_id"):
        if control_port != 8790:
            raise LiveControlError("机群启动必须指定已校验的 mission_id，不接受自定义航点", 400)
        if orchard_runtime_active():
            raise LiveControlError("果园运行必须指定已校验的 mission_id，不接受自定义航点", 400)
        _gateway_allows_empty_world_start(control_port)
        return body
    mission_id = body.get("mission_id")
    if not isinstance(mission_id, str) or mission_id not in ORCHARD_MISSION_REGISTRY:
        raise LiveControlError("果园任务不在服务端批准白名单中", 400)
    mission = orchard_mission(mission_id)
    selected = mission.get("mission") or {}
    if not mission.get("available") or mission_id != selected.get("id"):
        raise LiveControlError("果园任务不存在或未通过净空校验", 400)
    mission_path = ORCHARD_MISSION_REGISTRY[mission_id]
    full = json.loads(mission_path.read_text(encoding="utf-8"))
    if full.get("id") != mission_id or not full.get("validated"):
        raise LiveControlError("果园任务文件身份/校验状态异常", 400)
    payload = dict(body)
    payload.pop("mission_id", None)
    payload.update(full["start_request"])
    payload["mission_id"] = full["id"]
    payload["_orchard_gateway"] = True
    return payload


def check_confirmation(action: str, body: dict) -> None:
    if action in {"disarm", "force_disarm"} or body.get("disarm") is True \
            or body.get("force_disarm") is True or body.get("airborne_disarm") is True:
        raise LiveControlError("控制接口不提供空中 disarm", 400)
    expected = CONFIRMATIONS.get(action)
    if not expected:
        raise LiveControlError("不支持的飞控动作", 400)
    if body.get("confirmation") != expected:
        raise LiveControlError(f"该操作需要确认字段 confirmation={expected}", 400)
    if action == "start":
        is_orchard = body.get("_orchard_gateway") is True or orchard_runtime_active()
        expected_ack = "ORCHARD_SYNTHETIC_SITL" if is_orchard else "EMPTY_WORLD_SITL"
        if body.get("safety_ack") != expected_ack:
            raise LiveControlError(f"启动前必须确认 safety_ack={expected_ack}", 400)


def new_request_id() -> str:
    return f"web-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:12]}"


def _run_wsl(method: str, path: str, payload: dict | None = None,
             timeout: float = 6.0, control_port: int = 8790) -> dict:
    if not re.fullmatch(r"/(?:health|v1/status|v1/commands|v1/requests/[A-Za-z0-9_.:-]+(?:\?drone_id=[A-Za-z0-9_.:-]+)?)", path):
        raise LiveControlError("非法控制网关路径", 400)
    if not isinstance(control_port, int) or not 1 <= control_port <= 65535:
        raise LiveControlError("控制端口不合法", 400)
    if not TOKEN_PATH.is_file():
        raise LiveControlError("本机控制 Token 未初始化；请运行 scripts/live/init_control_token.py", 503)
    command = [
        "wsl.exe", "-d", "Ubuntu-24.04", "-u", "mango", "--",
        "python3", str(WSL_REQUEST), method, path, str(control_port),
    ]
    stdin = json.dumps(payload, ensure_ascii=False) if payload is not None else None
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            command, input=stdin, text=True, encoding="utf-8", errors="replace",
            capture_output=True, timeout=timeout, creationflags=creationflags,
        )
    except subprocess.TimeoutExpired as exc:
        raise LiveControlError("控制网关请求超时；不要重复提交，先按 request_id 查询", 504) from exc
    except OSError as exc:
        raise LiveControlError(f"无法启动 WSL 控制请求：{exc}", 503) from exc
    try:
        envelope = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        detail = (completed.stderr or completed.stdout or "")[-400:]
        raise LiveControlError(f"WSL 控制通道返回异常：{detail}", 502) from exc
    if envelope.get("transport_error"):
        raise LiveControlError("WSL 控制网关未连接或无响应；请启动 SITL 控制栈", 503)
    http_status = int(envelope.get("http_status", 0))
    body = envelope.get("body")
    if http_status >= 400:
        message = body.get("error") if isinstance(body, dict) else None
        status = 409 if http_status == 409 else 401 if http_status == 401 else 400 if http_status < 500 else 502
        raise LiveControlError(message or f"控制网关 HTTP {http_status}", status,
                               body=body if isinstance(body, dict) else None)
    if http_status != 200 and http_status != 202:
        raise LiveControlError(f"控制网关返回未预期 HTTP {http_status}", 502)
    return body if isinstance(body, dict) else {"data": body}


def sse_status(snapshot: dict | None) -> dict | None:
    """为 SSE 生成显式新鲜度；心跳不能掩盖冻结的控制快照。"""
    if not snapshot:
        return snapshot
    result = dict(snapshot)
    age = result.get("status_age_s")
    current_schema = result.get("schema") == "mango-live-flight-v1" and result.get("connected") is True
    stale = (
        result.get("status_stale") is True
        or result.get("status_fresh") is False
        or result.get("telemetry_fresh") is False
        or (current_schema and (result.get("status_fresh") is not True
                                or result.get("telemetry_fresh") is not True))
        or (isinstance(age, (int, float)) and age > 3)
        or result.get("cache_stale") is True
    )
    result["status_stale"] = stale
    if result.get("cache_stale") is True:
        result["connected"] = False
    return result


def _read_json_file(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def _valid_drone_id(value) -> str:
    if not isinstance(value, str) or not DRONE_ID_RE.fullmatch(value):
        raise LiveControlError("drone_id 缺失或格式不合法", 400)
    return value


def fleet_registry(active_only: bool = False) -> dict:
    """从当前活动 session 或 latest 历史 run 建立路由表。

    只读本地文件；不会因前端轮询而启动/停止任何进程。active_only=True
    用于命令入口：历史/已停止 run 不得作为发送目标。
    """
    session = _read_json_file(FLEET_SESSION_PATH)
    session_present = isinstance(session, dict) and bool(session.get("run_dir"))
    run_dir = None
    run_id = None
    source = None
    if isinstance(session, dict) and session.get("run_dir"):
        candidate = Path(str(session["run_dir"]))
        # WSL 写入的 /mnt/d/... 在 Windows 上不能直接读取，仅转换本工作区。
        posix = str(candidate).replace("\\", "/")
        marker = "/results/orchard_live/fleet_runs/"
        if (posix.startswith("/mnt/") and marker in posix
                and posix[5].lower() == SOURCE_DIR.drive[0].lower()):
            tail = posix.split(marker, 1)[1]
            candidate = RESULTS_DIR / "fleet_runs" / tail
        try:
            candidate = candidate.resolve()
            candidate.relative_to(FLEET_RUN_ROOT.resolve())
            run_dir = candidate
            run_id = str(session.get("run_id") or candidate.name)
            source = "orchard_fleet_session.json"
        except (OSError, ValueError):
            run_dir = None
    if run_dir is None and not active_only:
        run_id = None
        try:
            candidate = FLEET_LATEST_PATH.read_text(encoding="utf-8").strip()
            if re.fullmatch(r"[A-Za-z0-9_-]+", candidate):
                run_id = candidate
                run_dir = FLEET_RUN_ROOT / candidate
                source = "latest_fleet_run_id"
        except OSError:
            pass
    if run_dir is None or not run_dir.is_dir():
        return {"available": False, "run_id": run_id, "run_dir": None,
                "source": source, "fleet_session_present": session_present,
                "drones": [], "by_id": {},
                "error": "活动 fleet session 的 run_dir 无效，或未发现可路由 run；拒绝回落单机"}
    planned = _read_json_file(run_dir / "instances.planned.json")
    if not isinstance(planned, dict) or not isinstance(planned.get("instances"), list):
        return {"available": False, "run_id": run_id, "run_dir": str(run_dir),
                "source": source, "fleet_session_present": session_present,
                "drones": [], "by_id": {},
                "error": "机群 instances.planned.json 缺失或不合法"}
    manifest = _read_json_file(run_dir / "manifest.json")
    manifest = manifest if isinstance(manifest, dict) else {}
    drones = []
    by_id = {}
    seen_instances = set()
    seen_ports = set()
    for index, row in enumerate(planned["instances"]):
        if len(drones) >= 8:
            break
        if not isinstance(row, dict):
            continue
        try:
            drone_id = _valid_drone_id(row.get("drone_id"))
            instance = int(row.get("instance", index))
            port = int(row.get("control_port", 8790 + instance))
        except (LiveControlError, TypeError, ValueError):
            continue
        if (drone_id in by_id or instance in seen_instances or port in seen_ports
                or not 0 <= instance <= 7 or not 1 <= port <= 65535
                or row.get("namespace", f"px4_{instance}") != f"px4_{instance}"):
            continue
        seen_instances.add(instance)
        seen_ports.add(port)
        item = {
            "drone_id": drone_id, "instance": instance,
            "namespace": row.get("namespace") or f"px4_{instance}",
            "control_port": port, "run_dir": str(run_dir),
            "control_run_dir": str(run_dir / "control" / f"px4_{instance}"),
            "run_id": run_id, "pad_id": row.get("pad_id"),
            "zone_id": row.get("zone_id"),
        }
        drones.append(item)
        by_id[drone_id] = item
    stopped = (run_dir / "stop_requested").exists() or (run_dir / "stop_report.json").exists()
    return {
        "available": bool(drones), "run_id": run_id, "run_dir": str(run_dir),
        "source": source, "fleet_session_present": session_present,
        "active_session": source == "orchard_fleet_session.json" and not stopped,
        "fleet_count": int(manifest.get("fleet_count", len(drones))),
        "enable_mission": manifest.get("enable_mission"),
        "drones": drones, "by_id": by_id, "error": None if drones else "机群路由表为空",
    }


def _fleet_stale_row(drone: dict, error: str, cached: dict | None = None) -> dict:
    now = time.time()
    result = {
        "drone_id": drone["drone_id"], "run_id": drone.get("run_id"),
        "instance": drone.get("instance"), "connected": False,
        "status_stale": True, "cache_stale": True, "error": error,
        "server_time": now, "cached_status": None,
    }
    if cached:
        previous = dict(cached)
        previous["cache_age_s"] = round(max(0, now - float(previous.get("_cached_at", now))), 1)
        previous["cache_stale"] = True
        result["cached_status"] = previous
        result["last_status"] = {
            key: previous.get(key) for key in
            ("armed", "landed", "nav_state", "mission_state", "position_ned")
        }
    return result


def refresh_fleet_status(registry: dict | None = None, timeout: float = 2.0) -> dict:
    """逐机读取网关并按 drone_id 分缓存；单机故障不覆盖其他机。"""
    registry = registry or fleet_registry()
    now = time.time()
    rows = {}
    with _fleet_cache_lock:
        previous_cache = dict(_fleet_status_cache)
    for drone in registry.get("drones", []):
        drone_id = drone["drone_id"]
        cached = previous_cache.get(drone_id)
        if not registry.get("active_session", False):
            rows[drone_id] = _fleet_stale_row(
                drone, "非活动/已停止 run；未发起真实状态探测", cached)
            continue
        try:
            snapshot = _run_wsl("GET", "/v1/status", timeout=timeout,
                                control_port=drone["control_port"])
            returned_id = snapshot.get("drone_id")
            legacy_readonly = False
            if returned_id != drone_id:
                if returned_id is not None:
                    raise LiveControlError(
                        f"网关身份不匹配：期望 {drone_id}，实际 {returned_id}", 502)
                # B1 只读网关尚无 drone_id；端口来自本 run instances.planned.json，
                # 启动器已核对 /proc MANGO_ORCHARD_RUN_DIR。仅接受缺省，不接受错 ID。
                legacy_readonly = True
            expected_run = registry.get("run_id")
            returned_run = snapshot.get("run_id")
            if returned_run != expected_run:
                control_dir_run = f"px4_{drone['instance']}"
                if not (legacy_readonly and returned_run == control_dir_run):
                    raise LiveControlError("网关 run_id 缺失或与当前机群 run 不一致", 502)
            snapshot["run_id"] = expected_run or returned_run
            snapshot["drone_id"] = drone_id
            snapshot["identity_binding"] = ("legacy_readonly_port_and_run_env"
                                            if legacy_readonly else "drone_id_and_run_id")
            snapshot["control_port"] = drone["control_port"]
            snapshot = sse_status(snapshot)
            if snapshot.get("status_stale"):
                # 陈旧/断流遥测不得继续显示为可连接、可授权的本机状态。
                snapshot["connected"] = False
            snapshot["cache_stale"] = False
            snapshot["cache_age_s"] = 0.0
            snapshot["transport"] = "WSL_HTTP_LOOPBACK"
            snapshot["_cached_at"] = now
            with _fleet_cache_lock:
                _fleet_status_cache[drone_id] = dict(snapshot)
            rows[drone_id] = snapshot
        except LiveControlError as exc:
            rows[drone_id] = _fleet_stale_row(drone, str(exc), cached)
    for drone_id, cached in previous_cache.items():
        if drone_id not in rows and drone_id not in registry.get("by_id", {}):
            rows[drone_id] = _fleet_stale_row(
                {"drone_id": drone_id, "run_id": cached.get("run_id")},
                "该机已不在当前机群路由表，保留隔离的过期缓存", cached)
    items = [rows[d["drone_id"]] for d in registry.get("drones", [])]
    items += [row for drone_id, row in rows.items()
              if drone_id not in registry.get("by_id", {})]
    fresh_count = sum(1 for row in items if row.get("connected") and not row.get("status_stale"))
    return {
        "schema": "mango-fleet-live-status-v1", "mode": "SITL_ONLY",
        "fleet_mode": True, "run_id": registry.get("run_id"),
        "run_dir": registry.get("run_dir"), "available": registry.get("available", False),
        "error": registry.get("error"), "fleet_count": len(registry.get("drones", [])),
        "fresh_count": fresh_count, "stale_count": len(items) - fresh_count,
        "drones": items, "items": items, "server_time": now,
        "real_readonly_refresh_verified": False,
        "limitation": "离线实现/模拟注册表测试；8 机真实只读刷新与单机断流隔离仍待 B1",
    }


def fleet_status(refresh: bool = True) -> dict:
    registry = fleet_registry()
    if registry.get("available") and refresh:
        return refresh_fleet_status(registry)
    return {
        "schema": "mango-fleet-live-status-v1", "mode": "SITL_ONLY",
        "fleet_mode": True, "run_id": registry.get("run_id"),
        "run_dir": registry.get("run_dir"), "available": False,
        "fleet_count": 0, "fresh_count": 0, "stale_count": 0,
        "drones": [], "items": [], "error": registry.get("error"),
        "server_time": time.time(), "real_readonly_refresh_verified": False,
        "limitation": "尚无经 B1 验证的 8 机状态；不得据此声称真实机群已刷新",
    }


def status(drone_id: str | None = None, fleet: bool = False) -> dict:
    if fleet:
        return fleet_status()
    if drone_id is not None:
        drone_id = _valid_drone_id(drone_id)
        registry = fleet_registry()
        drone = registry.get("by_id", {}).get(drone_id)
        if drone is None:
            raise LiveControlError(f"未知 drone_id：{drone_id}", 404)
        result = refresh_fleet_status(registry)
        return result["drones"][next(i for i, d in enumerate(result["drones"])
                                     if d.get("drone_id") == drone_id)]
    # 本地快照由控制器原子替换，读取不会被冻结的 WSL HTTP 进程阻塞。
    # 有快照时直接给出新鲜/过期结论；完全没有快照时才探测旧网关。
    cached = read_session()
    if cached and not cached.get("cache_stale"):
        cached["transport"] = "LOCAL_ATOMIC_SESSION"
        return sse_status(cached)
    if cached:
        return {
            "connected": False,
            "mode": "SITL_ONLY",
            "error": "控制状态快照已过期",
            "cached": True,
            "cached_status": cached,
            "server_time": time.time(),
        }
    try:
        result = _run_wsl("GET", "/v1/status", timeout=2)
        result["transport"] = "WSL_HTTP_LOOPBACK"
        result = sse_status(result)
        if cached:
            result["mqtt_publish"] = {
                "server_time": result.get("server_time"),
                "session_age_s": cached.get("cache_age_s"),
            }
        return result
    except LiveControlError as exc:
        return {
            "connected": False,
            "mode": "SITL_ONLY",
            "error": str(exc),
            "cached": cached is not None,
            "cached_status": cached,
            "server_time": time.time(),
        }


def read_session() -> dict | None:
    path = RUNTIME_DIR / "live_flight_session.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            age = time.time() - float(value.get("server_time", 0))
            value["cache_age_s"] = round(max(0, age), 1)
            value["cache_stale"] = age > 3
            return value
    except (OSError, ValueError, TypeError):
        return None
    return None


def resolve_control_target(body: dict, registry: dict | None = None,
                           *, require_explicit: bool = False,
                           allow_inactive: bool = False) -> dict:
    """返回唯一目标；机群模式必须显式合法 drone_id，旧单机才可缺省。"""
    registry = registry if registry is not None else fleet_registry(active_only=True)
    supplied = body.get("drone_id") if isinstance(body, dict) else None
    fleet_session_present = bool(registry.get("fleet_session_present"))
    if supplied not in (None, ""):
        drone_id = _valid_drone_id(supplied)
        drone = registry.get("by_id", {}).get(drone_id)
        if drone is None:
            if (drone_id == DEFAULT_DRONE_ID and not registry.get("available")
                    and not fleet_session_present):
                return {"drone_id": drone_id, "control_port": 8790,
                        "run_id": None, "legacy_single": True}
            raise LiveControlError(f"未知 drone_id 或不在当前 run：{drone_id}", 404,
                                   drone_id=drone_id)
        if not registry.get("active_session", False) and not allow_inactive:
            raise LiveControlError("该机群 run 不是活动会话，拒绝发送命令", 409,
                                   drone_id=drone_id)
        return drone
    if require_explicit and registry.get("available"):
        raise LiveControlError("机群请求必须显式携带 drone_id", 400)
    if registry.get("available") or fleet_session_present:
        if not registry.get("active_session", False) and not allow_inactive:
            raise LiveControlError("机群 run 不是活动会话或路由表不可用，拒绝发送命令", 409)
        raise LiveControlError("机群命令必须显式携带有效 drone_id", 400)
    return {"drone_id": DEFAULT_DRONE_ID, "control_port": 8790,
            "run_id": None, "legacy_single": True}


def send_command(action: str, body: dict, registry: dict | None = None) -> dict:
    target = resolve_control_target(body, registry)
    if target["control_port"] == 8790:
        body = prepared_start_payload(body)
    else:
        body = prepared_start_payload(body, control_port=target["control_port"])
    check_confirmation(action, body)
    request_id = str(body.get("request_id") or new_request_id())
    if not REQUEST_ID_RE.fullmatch(request_id):
        raise LiveControlError("request_id 格式不合法", 400)
    payload = dict(body)
    payload.update({
        "action": action,
        "request_id": request_id,
        "drone_id": target["drone_id"],
        "timestamp": time.time(),
    })
    # 这些是平台 UI 确认字段，不应转发给飞控状态机。
    payload.pop("confirmation", None)
    payload.pop("safety_ack", None)
    payload.pop("_orchard_gateway", None)
    try:
        wsl_options = {"timeout": 7}
        if target["control_port"] != 8790:
            wsl_options["control_port"] = target["control_port"]
        result = _run_wsl("POST", "/v1/commands", payload, **wsl_options)
        result["request_id"] = request_id
        result["drone_id"] = target["drone_id"]
        result["run_id"] = target.get("run_id") or result.get("run_id")
        result["delivery"] = "ACCEPTED_NO_AUTOMATIC_RETRY"
        return result
    except LiveControlError as exc:
        exc.request_id = request_id
        exc.drone_id = target["drone_id"]
        raise


def fleet_rtl(body: dict, registry: dict | None = None) -> dict:
    """全场 RTL：每机独立 request_id、独立一次 POST、逐机汇总，绝不重试。"""
    if not isinstance(body, dict):
        raise LiveControlError("请求体必须是对象", 400)
    check_confirmation("rtl", body)
    if body.get("drone_id") not in (None, ""):
        raise LiveControlError("全场 RTL 不接受单机 drone_id；单机请使用普通命令入口", 400)
    requested_ids = body.get("request_ids") or {}
    if not isinstance(requested_ids, dict):
        raise LiveControlError("request_ids 必须是按 drone_id 索引的对象", 400)
    registry = registry or fleet_registry(active_only=True)
    unknown_ids = set(requested_ids) - set(registry.get("by_id", {}))
    if unknown_ids:
        raise LiveControlError("request_ids 含当前机群未知的 drone_id", 400)
    drones = registry.get("drones", [])
    if not drones or not registry.get("active_session", False):
        raise LiveControlError("当前没有活动且可执行全场 RTL 的机群目标", 409)
    batch_id = str(body.get("batch_id") or f"fleet-rtl-{uuid.uuid4().hex}")
    results = []
    for drone in drones:
        drone_id = drone["drone_id"]
        request_id = requested_ids.get(drone_id) or new_request_id()
        item_body = {
            "request_id": request_id, "drone_id": drone_id,
            "confirmation": body.get("confirmation"),
        }
        try:
            result = send_command("rtl", item_body, registry=registry)
            results.append({"drone_id": drone_id, "request_id": request_id,
                            "ok": True, "result": result,
                            "delivery": "SINGLE_POST_NO_AUTOMATIC_RETRY"})
        except LiveControlError as exc:
            results.append({"drone_id": drone_id, "request_id": request_id,
                            "ok": False, "error": str(exc), "status": exc.status,
                            "gateway_receipt": exc.body or None,
                            "delivery": "SINGLE_POST_NO_AUTOMATIC_RETRY"})
    accepted = sum(1 for item in results if item["ok"])
    return {
        "schema": "mango-fleet-rtl-result-v1", "batch_id": batch_id,
        "run_id": registry.get("run_id"), "drone_count": len(results),
        "accepted_count": accepted, "failed_count": len(results) - accepted,
        "all_accepted": accepted == len(results), "results": results,
        "delivery": "PER_DRONE_EXACTLY_ONCE_ATTEMPT_NO_AUTOMATIC_RETRY",
        "airborne_disarm": "NOT_PROVIDED", "server_time": time.time(),
    }


def request_status(request_id: str, drone_id: str | None = None) -> dict:
    if not REQUEST_ID_RE.fullmatch(request_id):
        raise LiveControlError("request_id 格式不合法", 400)
    registry = fleet_registry()
    if drone_id is None and (registry.get("available")
                             or registry.get("fleet_session_present")):
        raise LiveControlError("机群回执查询必须显式携带 drone_id", 400)
    if drone_id is None:
        return _run_wsl("GET", f"/v1/requests/{request_id}", timeout=5)
    target = resolve_control_target({"drone_id": drone_id}, registry,
                                    allow_inactive=True)
    query = f"?drone_id={quote(target['drone_id'], safe='')}"
    wsl_options = {"timeout": 5}
    if target["control_port"] != 8790:
        wsl_options["control_port"] = target["control_port"]
    result = _run_wsl("GET", f"/v1/requests/{request_id}{query}", **wsl_options)
    result["drone_id"] = target["drone_id"]
    return result


def latest_run_id() -> str | None:
    try:
        value = (RESULTS_DIR / "latest_run_id").read_text(encoding="utf-8").strip()
        if re.fullmatch(r"[A-Za-z0-9_-]+", value):
            return value
    except OSError:
        pass
    directories = sorted((p.name for p in RESULTS_DIR.iterdir() if p.is_dir()), reverse=True) \
        if RESULTS_DIR.is_dir() else []
    return directories[0] if directories else None


def write_platform_audit_fallback(entry: dict) -> None:
    """MySQL 审计不可用时的追加式降级记录；不回滚已执行的飞控命令。"""
    path = RUNTIME_DIR / "platform_audit_fallback.jsonl"
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    safe = {key: value for key, value in entry.items()
            if key not in {"token", "control_token", "password"}}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(safe, ensure_ascii=False, allow_nan=False) + "\n")


def _audit_file(path: Path, limit: int, drone_id: str | None = None) -> list[dict]:
    items = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        for line in lines[-max(limit * 4, limit):]:
            try:
                item = json.loads(line)
                if drone_id is not None and item.get("drone_id") != drone_id:
                    continue
                # 防御性脱敏：永不返回疑似 Token 的字段。
                item.pop("token", None)
                item.pop("control_token", None)
                items.append(item)
            except (json.JSONDecodeError, AttributeError):
                continue
    except FileNotFoundError:
        pass
    return items


def audit(limit: int = 100, drone_id: str | None = None) -> dict:
    if drone_id is not None:
        drone_id = _valid_drone_id(drone_id)
    registry = fleet_registry()
    if registry.get("available"):
        items = []
        sources = []
        for drone in registry["drones"]:
            if drone_id is not None and drone["drone_id"] != drone_id:
                continue
            control_dir = drone.get("control_run_dir") or (
                Path(drone["run_dir"]) / "control" / f"px4_{drone['instance']}")
            path = Path(control_dir) / "control_audit.jsonl"
            rows = _audit_file(path, limit)
            for row in rows:
                row.setdefault("drone_id", drone["drone_id"])
                row.setdefault("run_id", registry.get("run_id"))
            items.extend(rows)
            sources.append({"drone_id": drone["drone_id"], "path": str(path)})
        items.sort(key=lambda row: float(row.get("time") or 0), reverse=True)
        return {"run_id": registry.get("run_id"), "fleet_mode": True,
                "drone_id": drone_id, "sources": sources, "items": items[:limit]}
    candidates = []
    for root in (RESULTS_DIR, LEGACY_RESULTS_DIR):
        try:
            run_id = (root / "latest_run_id").read_text(encoding="utf-8").strip()
            if re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
                path = root / run_id / "control_audit.jsonl"
                if path.is_file():
                    candidates.append((path.stat().st_mtime, root, run_id, path))
        except (OSError, ValueError):
            continue
    if not candidates:
        return {"run_id": None, "items": []}
    _, results_root, run_id, path = max(candidates, key=lambda item: item[0])
    items = _audit_file(path, limit, drone_id)
    return {"run_id": run_id, "results_dir": str(results_root),
            "drone_id": drone_id, "items": list(reversed(items))[:limit]}


def mqtt_status() -> dict:
    path = RUNTIME_DIR / "mqtt_state.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            age = time.time() - float(value.get("updated_at", 0))
            value["state_age_s"] = round(max(0, age), 1)
            # 状态文件由桥接每次消息/重连更新；超过 20 s 未刷新不直接判
            # Broker 断开（无消息时也可能空转），但提示状态可能陈旧。
            value["state_stale"] = age > 20
            return value
    except (OSError, ValueError, TypeError):
        pass
    return {"connected": False, "configured": False,
            "message": "MQTT 桥接尚未启动或尚未生成状态文件"}


def mqtt_devices() -> list[dict]:
    try:
        import mqtt_store
        devices = mqtt_store.load_devices()
        state = mqtt_status()
        result = []
        for device_id, row in devices.items():
            item = {key: value for key, value in row.items() if key != "token_hash"}
            live = (state.get("devices") or {}).get(device_id, {})
            fresh = live.get("last_message_at") and time.time() - float(live["last_message_at"]) < 20
            item.update({
                "status": "MQTT_ONLINE" if state.get("connected") and fresh
                else "MQTT_REGISTERED",
                "status_label": "MQTT 模拟节点在线" if state.get("connected") and fresh
                else "MQTT 已登记/等待消息",
                "origin": "MQTT_SIMULATED",
                "last_seen_at": live.get("last_message_at"),
                "latest": live.get("last_payload") or {},
                "simulated": True,
            })
            result.append(item)
        return result
    except (ImportError, OSError, ValueError):
        return []


def mqtt_telemetry(device_id: str, limit: int = 30) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{3,80}", device_id):
        raise LiveControlError("device_id 格式不合法", 400)
    try:
        import mqtt_store
        if device_id not in mqtt_store.load_devices():
            raise LiveControlError("MQTT 设备不存在", 404)
        rows = mqtt_store.recent_telemetry(device_id, min(100, max(1, limit)))
        return {"items": rows, "storage": "LOCAL_JSONL", "simulated": True}
    except ImportError as exc:
        raise LiveControlError("MQTT 存储模块不可用", 503) from exc
