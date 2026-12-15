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
import time
import uuid

PLATFORM_DIR = Path(__file__).resolve().parent
SOURCE_DIR = PLATFORM_DIR.parent
RUNTIME_DIR = PLATFORM_DIR / "runtime"
# 果园运行的审计/回执写入自己的 run 目录；旧空场景仍使用 live_control。
RESULTS_DIR = SOURCE_DIR / "results" / "orchard_live"
LEGACY_RESULTS_DIR = SOURCE_DIR / "results" / "live_control"
ORCHARD_DIR = SOURCE_DIR / "scene" / "showcase" / "sculta_orchard_trial"
ORCHARD_MISSION_PATH = ORCHARD_DIR / "orchard_mission.json"
ORCHARD_MANIFEST_PATH = ORCHARD_DIR / "live_orchard_manifest.json"
ORCHARD_RUNTIME_PATH = RUNTIME_DIR / "orchard_live_session.json"
_wsl_request_win = SOURCE_DIR / "scripts" / "live" / "wsl_http_request.py"
# wsl.exe 不会自动转换作为 Linux argv 传入的 Windows 绝对路径。
_wsl_request_path = str(_wsl_request_win)
if re.match(r"^[A-Za-z]:[\\/]", _wsl_request_path):
    _drive = _wsl_request_path[0].lower()
    _relative = _wsl_request_path[3:].replace("\\", "/")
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
    def __init__(self, message: str, status: int = 502, request_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.request_id = request_id


def orchard_mission() -> dict:
    try:
        mission = json.loads(ORCHARD_MISSION_PATH.read_text(encoding="utf-8"))
        manifest = json.loads(ORCHARD_MANIFEST_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"available": False, "mission": None, "manifest": None}
    except (OSError, ValueError) as exc:
        return {"available": False, "error": f"果园任务清单不可读：{exc}",
                "mission": None, "manifest": None}
    available = bool(mission.get("validated")) and not mission.get("clearance", {}).get("conflict_count")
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
            "clearance": {
                "conflict_count": mission.get("clearance", {}).get("conflict_count"),
                "segment_sample_count": mission.get("clearance", {}).get("segment_sample_count"),
            },
        } if available else None,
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


def _gateway_allows_empty_world_start() -> bool:
    """启动前确认当前网关身份；标记丢失/无法查询时 fail closed。"""
    try:
        current = _run_wsl("GET", "/v1/status", timeout=3)
    except LiveControlError as exc:
        raise LiveControlError(
            "无法确认当前 SITL 网关是空场景还是果园，已拒绝自定义启动；请先恢复状态通道", 503
        ) from exc
    if "orchard" not in current:
        raise LiveControlError("控制网关未报告场景身份，已拒绝自定义航点启动", 503)
    if current.get("orchard"):
        raise LiveControlError("果园运行必须指定已校验的 mission_id，不接受自定义航点", 400)
    return True


def prepared_start_payload(body: dict) -> dict:
    """网页只给 mission_id；实际航点从本机批准文件读取。"""
    if body.get("action") != "start":
        return body
    if not body.get("mission_id"):
        if orchard_runtime_active():
            raise LiveControlError("果园运行必须指定已校验的 mission_id，不接受自定义航点", 400)
        _gateway_allows_empty_world_start()
        return body
    mission = orchard_mission()
    selected = mission.get("mission") or {}
    if not mission.get("available") or body.get("mission_id") != selected.get("id"):
        raise LiveControlError("果园任务不存在或未通过净空校验", 400)
    full = json.loads(ORCHARD_MISSION_PATH.read_text(encoding="utf-8"))
    payload = dict(body)
    payload.pop("mission_id", None)
    payload.update(full["start_request"])
    payload["mission_id"] = full["id"]
    payload["_orchard_gateway"] = True
    return payload


def check_confirmation(action: str, body: dict) -> None:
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
             timeout: float = 6.0) -> dict:
    if not re.fullmatch(r"/(?:health|v1/status|v1/commands|v1/requests/[A-Za-z0-9_.:-]+)", path):
        raise LiveControlError("非法控制网关路径", 400)
    if not TOKEN_PATH.is_file():
        raise LiveControlError("本机控制 Token 未初始化；请运行 scripts/live/init_control_token.py", 503)
    command = [
        "wsl.exe", "-d", "Ubuntu-24.04", "-u", "mango", "--",
        "python3", str(WSL_REQUEST), method, path,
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
        raise LiveControlError(message or f"控制网关 HTTP {http_status}", status)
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


def status() -> dict:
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


def send_command(action: str, body: dict) -> dict:
    body = prepared_start_payload(body)
    check_confirmation(action, body)
    request_id = str(body.get("request_id") or new_request_id())
    if not REQUEST_ID_RE.fullmatch(request_id):
        raise LiveControlError("request_id 格式不合法", 400)
    payload = dict(body)
    payload.update({
        "action": action,
        "request_id": request_id,
        "timestamp": time.time(),
    })
    # 这些是平台 UI 确认字段，不应转发给飞控状态机。
    payload.pop("confirmation", None)
    payload.pop("safety_ack", None)
    payload.pop("_orchard_gateway", None)
    try:
        result = _run_wsl("POST", "/v1/commands", payload, timeout=7)
        result["request_id"] = request_id
        result["delivery"] = "ACCEPTED_NO_AUTOMATIC_RETRY"
        return result
    except LiveControlError as exc:
        exc.request_id = request_id
        raise


def request_status(request_id: str) -> dict:
    if not REQUEST_ID_RE.fullmatch(request_id):
        raise LiveControlError("request_id 格式不合法", 400)
    return _run_wsl("GET", f"/v1/requests/{request_id}", timeout=5)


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


def audit(limit: int = 100) -> dict:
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
    items = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        for line in lines[-limit:]:
            try:
                item = json.loads(line)
                # 防御性脱敏：永不返回疑似 Token 的字段。
                item.pop("token", None)
                item.pop("control_token", None)
                items.append(item)
            except json.JSONDecodeError:
                continue
    except FileNotFoundError:
        pass
    return {"run_id": run_id, "results_dir": str(results_root), "items": list(reversed(items))}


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
