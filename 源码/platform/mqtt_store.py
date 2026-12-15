#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MQTT 模拟设备与遥测存储。

默认使用 platform/runtime/mqtt_devices.json（仅 SHA-256 token 哈希）和
runtime/telemetry/<id>.jsonl，保证本机协议联调不依赖中心库。若显式配置
MANGO_MYSQL_SYNC=1 且数据库可用，再同步到现有 device/telemetry 表。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time

RUNTIME_DIR = Path(__file__).resolve().parent / "runtime"
DEVICES_PATH = RUNTIME_DIR / "mqtt_devices.json"
STATE_PATH = RUNTIME_DIR / "mqtt_state.json"
TELEMETRY_DIR = RUNTIME_DIR / "telemetry"
MYSQL_OUTBOX_PATH = RUNTIME_DIR / "mysql_sync_outbox.json"
LOCK = threading.RLock()
DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{3,80}$")


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def load_devices() -> dict:
    try:
        value = json.loads(DEVICES_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_devices(devices: dict) -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    temp = DEVICES_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(devices, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(DEVICES_PATH)


def ensure_sim_device(device_id: str = "MQTT-SIM-01") -> tuple[dict, str, bool]:
    if not DEVICE_ID_RE.fullmatch(device_id):
        raise ValueError("device_id 格式不合法")
    with LOCK:
        devices = load_devices()
        token_name = "mqtt_sim_token" if device_id == "MQTT-SIM-01" \
            else f"mqtt_sim_token_{device_id}"
        token_path = RUNTIME_DIR / token_name
        existing = devices.get(device_id)
        if existing:
            current = ""
            try:
                current = token_path.read_text(encoding="utf-8").strip()
            except OSError:
                pass
            if current and hmac.compare_digest(
                    existing.get("token_hash", ""), token_hash(current)):
                return public_device(existing), "", False
            # 注册表与 Token 文件不一致（例如文件被另一轮初始化覆盖）时，
            # 不能返回空 token；原子轮换该模拟设备密钥并写回本机文件。
            token = "mango_mqtt_" + secrets.token_urlsafe(28)
            existing["token_hash"] = token_hash(token)
            existing["ingest_enabled"] = True
            save_devices(devices)
            created = False
        else:
            token = "mango_mqtt_" + secrets.token_urlsafe(28)
            existing = {
                "id": device_id,
                "name": "模拟果园环境节点 01",
                "type": "sensor",
                "model": "SIMULATED_ESP32_ENV",
                "protocol": "MQTT",
                "origin": "MQTT_SIMULATED",
                "location": "本机模拟；非真实样地",
                "created_at": now_iso(),
                "token_hash": token_hash(token),
                "ingest_enabled": True,
            }
            devices[device_id] = existing
            save_devices(devices)
            created = True
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        temp = token_path.with_suffix(".tmp")
        temp.write_text(token, encoding="utf-8")
        temp.replace(token_path)
        try:
            token_path.chmod(0o600)
        except OSError:
            pass
        return public_device(existing), token, created


def public_device(device: dict) -> dict:
    return {key: value for key, value in device.items() if key != "token_hash"} | {
        "status": "MQTT_REGISTERED",
        "status_label": "MQTT 已登记",
        "simulated": True,
    }


def authenticate(device_id: str, token: str) -> dict | None:
    device = load_devices().get(device_id)
    if not device or not device.get("ingest_enabled"):
        return None
    if not token or not hmac.compare_digest(device.get("token_hash", ""), token_hash(token)):
        return None
    return device


def append_telemetry(device_id: str, payload: dict, message_id: str | None = None) -> dict:
    TELEMETRY_DIR.mkdir(parents=True, exist_ok=True)
    path = TELEMETRY_DIR / f"{device_id}.jsonl"
    received_at = now_iso()
    record = {
        "received_at": received_at,
        "transport": "MQTT",
        "simulated": True,
        "message_id": message_id,
        "payload": payload,
    }
    with LOCK:
        # 消息 ID 去重只保留最近 2000 个，避免无限扫描；broker QoS1 重放不重复追加。
        if message_id and path.exists():
            lines = path.read_text(encoding="utf-8").splitlines()[-2000:]
            for line in reversed(lines):
                try:
                    if json.loads(line).get("message_id") == message_id:
                        return {"duplicate": True, "received_at": received_at}
                except json.JSONDecodeError:
                    continue
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
    return {"duplicate": False, "received_at": received_at}


def recent_telemetry(device_id: str, limit: int = 30) -> list[dict]:
    if not DEVICE_ID_RE.fullmatch(device_id):
        return []
    path = TELEMETRY_DIR / f"{device_id}.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
        return [json.loads(line) for line in lines if line.strip()]
    except (OSError, json.JSONDecodeError):
        return []


def _read_outbox() -> list[dict]:
    try:
        value = json.loads(MYSQL_OUTBOX_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _write_outbox(rows: list[dict]) -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    # 绝不能用“最后 N 条”直接截断：旧 pending 可能排在新 synced 之前。
    # pending 全量保留，synced 仅留最近 500 条用于排查。
    pending = [row for row in rows if not row.get("synced_at")]
    synced = [row for row in rows if row.get("synced_at")][-500:]
    temp = MYSQL_OUTBOX_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(pending + synced, ensure_ascii=False), encoding="utf-8")
    temp.replace(MYSQL_OUTBOX_PATH)


def mysql_outbox_enqueue(device_id: str, payload: dict, message_id: str | None) -> str:
    """持久化待同步项；同一设备+消息 ID 不重复入队。"""
    with LOCK:
        rows = _read_outbox()
        if message_id and any(row.get("device_id") == device_id
                              and row.get("message_id") == message_id
                              and not row.get("synced_at") for row in rows):
            return next(row["outbox_id"] for row in rows
                        if row.get("device_id") == device_id
                        and row.get("message_id") == message_id
                        and not row.get("synced_at"))
        outbox_id = secrets.token_hex(12)
        rows.append({
            "outbox_id": outbox_id, "device_id": device_id, "payload": payload,
            "message_id": message_id, "created_at": time.time(), "synced_at": None,
        })
        # 已成功记录只保留最近 500 条；pending 不因总量裁剪而丢失。
        pending = [row for row in rows if not row.get("synced_at")]
        synced = [row for row in rows if row.get("synced_at")][-500:]
        _write_outbox(pending + synced)
        return outbox_id


def mysql_outbox_pending(limit: int = 20) -> list[dict]:
    with LOCK:
        return [dict(row) for row in _read_outbox() if not row.get("synced_at")][:limit]


def mysql_outbox_mark_synced(outbox_ids: list[str]) -> None:
    ids = set(outbox_ids)
    with LOCK:
        rows = _read_outbox()
        now = time.time()
        for row in rows:
            if row.get("outbox_id") in ids:
                row["synced_at"] = now
        _write_outbox(rows)


def mysql_outbox_count() -> int:
    with LOCK:
        return sum(1 for row in _read_outbox() if not row.get("synced_at"))


def write_state(update: dict) -> dict:
    state = {"updated_at": time.time(), **update}
    with LOCK:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        temp = STATE_PATH.with_suffix(".tmp")
        temp.write_text(json.dumps(state, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        temp.replace(STATE_PATH)
    return state


def read_state() -> dict:
    try:
        value = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def mysql_sync_enabled() -> bool:
    return os.environ.get("MANGO_MYSQL_SYNC", "0") == "1"
