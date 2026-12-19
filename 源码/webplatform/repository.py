#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台业务 MySQL 仓储及与既有 React API 兼容的序列化。"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime
from typing import Any

from . import auth
from .auth import iso_now, token_hash
from .db import transaction

DEVICE_KEYS = ("temperature", "humidity", "wind_speed", "battery",
               "latitude", "longitude", "altitude", "status")


def _loads(text: Any, default):
    if text in (None, ""):
        return default
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def new_device_id() -> str:
    return f"DEV-{datetime.now():%Y%m%d}-{secrets.token_hex(3).upper()}"


def public_device(row: dict) -> dict:
    latest = _loads(row.get("latest_json"), {})
    return {
        "id": row["id"],
        "name": row["name"],
        "type": row["dtype"],
        "model": row.get("model"),
        "protocol": row["protocol"],
        "location": row.get("location"),
        "created_at": row.get("created_at"),
        "last_seen_at": row.get("last_seen_at"),
        "telemetry_count": int(row.get("telemetry_count") or 0),
        "status": "NEVER_REPORTED" if not row.get("last_seen_at") else "HTTP_REPORTED",
        "status_label": "等待首次上报" if not row.get("last_seen_at") else "已有 HTTP 上报",
        "origin": "REGISTERED_MYSQL",
        "ingest_enabled": bool(row.get("ingest_enabled", 1)),
        "adapter_status": row.get("adapter_status"),
        "latest": latest,
        "created_by": row.get("created_by"),
    }


def create_device(conn, *, body: dict, user: dict) -> tuple[dict, str]:
    name = str(body.get("name", "")).strip()
    dtype = body.get("type", "sensor")
    protocol = body.get("protocol", "HTTP")
    if not 2 <= len(name) <= 40:
        raise ValueError("设备名称需为 2~40 个字符")
    if dtype not in {"drone", "sensor", "edge", "gateway"}:
        raise ValueError("不支持的设备类型")
    if protocol not in {"HTTP", "MQTT", "ROS2", "MAVLink"}:
        raise ValueError("不支持的接入协议")
    token = "mango_" + secrets.token_urlsafe(24)
    device_id = new_device_id()
    created_at = iso_now()
    adapter = "READY_FOR_HTTP" if protocol == "HTTP" else "REGISTERED_ADAPTER_NOT_RUNNING"
    with transaction(conn):
        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO device "
                "(id,name,dtype,model,protocol,location,created_at,token_hash,"
                "token_prefix,ingest_enabled,adapter_status,created_by,source) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'WEB')",
                (device_id, name, dtype,
                 str(body.get("model", "自定义设备")).strip()[:120] or "自定义设备",
                 protocol, str(body.get("location", "未填写位置")).strip()[:160],
                 created_at, token_hash(token), token[:12],
                 1 if protocol == "HTTP" else 0, adapter, user["id"]),
            )
        from .auth import audit
        audit(conn, user=user, action="DEVICE_CREATE", object_type="DEVICE",
              object_id=device_id, result="SUCCESS", detail={"protocol": protocol})
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM device WHERE id=%s", (device_id,))
            row = cursor.fetchone()
    result = public_device(row)
    result.update({
        "token": token,
        "token_notice": "密钥仅本次显示，服务只保存 SHA-256 哈希；请立即复制保存。",
        "ingest_url": f"/api/ingest/{device_id}",
        "adapter_notice": "HTTP JSON 上报已可用。" if protocol == "HTTP"
        else "仅完成登记；对应 MQTT/ROS 2/MAVLink 适配器尚未启动，不会显示为已连接。",
    })
    return result, token


def business_summary(conn) -> dict:
    """返回 MySQL 业务表计数、地块元数据与事件分类统计（供页面口径核对）。"""
    tables = ("plot", "tree", "obstacle", "event", "device", "telemetry",
              "event_review", "mission_draft", "route_draft")
    counts = {}
    with conn.cursor() as cursor:
        for table in tables:
            cursor.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
            counts[table] = int(cursor.fetchone()["n"])
        cursor.execute(
            "SELECT plot_id,name,area_mu,tree_count,data_origin,row_spacing_m,"
            "tree_spacing_m,slope_mean_deg,slope_max_deg FROM plot ORDER BY plot_id"
        )
        plots = cursor.fetchall()
        cursor.execute(
            "SELECT category, COUNT(*) AS n FROM event GROUP BY category ORDER BY category"
        )
        event_categories = {row["category"]: int(row["n"]) for row in cursor.fetchall()}
        cursor.execute(
            "SELECT truth_label, COUNT(*) AS n FROM event GROUP BY truth_label ORDER BY truth_label"
        )
        event_truth = {row["truth_label"]: int(row["n"]) for row in cursor.fetchall()}
    return {
        "counts": counts,
        "plots": plots,
        "event_category_counts": event_categories,
        "event_truth_counts": event_truth,
    }


def list_trees(conn, *, plot_id: str = "P01", page: int = 1, page_size: int = 25,
               search: str = "") -> dict:
    """分页读取 MySQL 株级属性表；只读，不修改数据。"""
    plot_id = str(plot_id or "").strip()
    if not plot_id or len(plot_id) > 40:
        raise ValueError("plot_id 不合法")
    page = max(1, int(page))
    page_size = min(200, max(1, int(page_size)))
    search = str(search or "").strip()[:60]
    where = "plot_id=%s"
    params: list[Any] = [plot_id]
    if search:
        where += " AND (tree_id LIKE %s OR block_id LIKE %s)"
        like = f"%{search}%"
        params.extend([like, like])
    offset = (page - 1) * page_size
    with conn.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) AS n FROM tree WHERE {where}", params)
        total = int(cursor.fetchone()["n"])
        cursor.execute(
            "SELECT tree_id,plot_id,row_no,col_no,x,y,z,height_m,crown_diam_m,"
            "crown_volume_m3,canopy_density,health_class,block_id,mesh_lod,updated_at "
            f"FROM tree WHERE {where} ORDER BY row_no,col_no LIMIT %s OFFSET %s",
            [*params, page_size, offset],
        )
        rows = cursor.fetchall()
    return {
        "plot_id": plot_id,
        "page": page,
        "page_size": page_size,
        "total": total,
        "items": rows,
    }


def list_devices(conn) -> list[dict]:
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT * FROM device WHERE source IN ('WEB','LEGACY_JSON') "
            "ORDER BY created_at,id"
        )
        return [public_device(row) for row in cursor.fetchall()]


def get_device_row(conn, device_id: str, for_update: bool = False) -> dict | None:
    suffix = " FOR UPDATE" if for_update else ""
    with conn.cursor() as cursor:
        cursor.execute(f"SELECT * FROM device WHERE id=%s{suffix}", (device_id,))
        return cursor.fetchone()


def authenticate_device(row: dict, token: str) -> bool:
    expected = row.get("token_hash") or ""
    actual = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return bool(token) and hmac.compare_digest(expected, actual)


def ingest_telemetry(conn, *, device_id: str, payload: dict, remote: str | None,
                    token: str, source_key: str | None = None) -> tuple[dict, bool]:
    """插入遥测并原子更新计数；同一 source_key 重放不重复计数。"""
    with transaction(conn):
        row = get_device_row(conn, device_id, for_update=True)
        if row is None:
            raise FileNotFoundError("设备不存在")
        if row.get("protocol") != "HTTP" or not row.get("ingest_enabled"):
            raise PermissionError("该设备未启用 HTTP 上报；其他协议适配器尚未运行")
        if not authenticate_device(row, token):
            raise PermissionError("设备密钥无效")
        received_at = iso_now()
        latest = {key: payload[key] for key in DEVICE_KEYS if key in payload}
        with conn.cursor() as cursor:
            if source_key:
                cursor.execute(
                    "SELECT id FROM telemetry WHERE device_id=%s AND source_key=%s",
                    (device_id, source_key),
                )
                existing = cursor.fetchone()
                if existing:
                    return {"received_at": received_at, "duplicate": True}, False
            cursor.execute(
                "INSERT INTO telemetry "
                "(device_id,received_at,remote,payload_json,source_key) "
                "VALUES (%s,%s,%s,%s,%s)",
                (device_id, received_at, (remote or "")[:64] or None,
                 json.dumps(payload, ensure_ascii=False, allow_nan=False),
                 source_key[:255] if source_key else None),
            )
            cursor.execute(
                "UPDATE device SET last_seen_at=%s,telemetry_count=telemetry_count+1,"
                "latest_json=%s WHERE id=%s",
                (received_at, json.dumps(latest, ensure_ascii=False), device_id),
            )
    return {"received_at": received_at, "duplicate": False}, True


def list_telemetry(conn, device_id: str, limit: int) -> list[dict]:
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT received_at,remote,payload_json FROM telemetry "
            "WHERE device_id=%s ORDER BY id DESC LIMIT %s",
            (device_id, limit),
        )
        rows = list(reversed(cursor.fetchall()))
    return [{
        "received_at": row["received_at"], "remote": row.get("remote"),
        "payload": _loads(row["payload_json"], {}),
    } for row in rows]


def review_key(group_no: int, event_id: str) -> str:
    return f"g{int(group_no):02d}:{event_id}"


def review_map(conn) -> dict[str, dict]:
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT review_key,status,note,reviewed_at,reviewer_name,reviewed_by "
            "FROM event_review"
        )
        rows = cursor.fetchall()
    return {
        row["review_key"]: {
            "status": row["status"], "note": row.get("note"),
            "reviewed_at": row["reviewed_at"], "reviewer": row["reviewer_name"],
            "reviewed_by": row.get("reviewed_by"),
        } for row in rows
    }


def upsert_review(conn, *, group_no: int, event_id: str, status: str, note: str,
                  user: dict, ip: str | None = None) -> dict | None:
    key = review_key(group_no, event_id)
    now = iso_now()
    with transaction(conn):
        with conn.cursor() as cursor:
            if status == "REOPENED":
                cursor.execute("DELETE FROM event_review WHERE review_key=%s", (key,))
                result = None
            else:
                cursor.execute(
                    """
                    INSERT INTO event_review
                    (review_key,group_no,event_id,status,note,reviewed_at,
                     reviewer_name,reviewed_by)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    ON DUPLICATE KEY UPDATE status=VALUES(status),note=VALUES(note),
                      reviewed_at=VALUES(reviewed_at),reviewer_name=VALUES(reviewer_name),
                      reviewed_by=VALUES(reviewed_by)
                    """,
                    (key, group_no, event_id, status, note, now,
                     user["display_name"], user["id"]),
                )
                result = {"status": status, "note": note, "reviewed_at": now,
                          "reviewer": user["display_name"], "reviewed_by": user["id"]}
        from .auth import audit
        audit(conn, user=user, action="EVENT_REVIEW", object_type="EVENT",
              object_id=event_id, result="SUCCESS", ip=ip,
              detail={"group": group_no, "status": status})
    return result


def mission_from_row(row: dict) -> dict:
    payload = _loads(row.get("payload_json"), {})
    base = {
        "id": row["id"], "name": row["name"], "type": row.get("mission_type"),
        "device_id": row.get("device_id"), "route_id": row.get("route_id"),
        "scheduled_at": row.get("scheduled_at"), "notes": row.get("notes"),
        "status": row["status"], "status_label": row.get("status_label"),
        "origin": row.get("origin"), "created_at": row.get("created_at"),
        "created_by": row.get("created_by"),
        "dispatch_enabled": False,
        "notice": "仅保存任务草稿；未连接调度器或飞控，不会执行起飞。",
    }
    if isinstance(payload, dict):
        base.update({key: value for key, value in payload.items()
                     if key not in base or key in {"notice", "duration_s"}})
    return base


def create_mission(conn, *, body: dict, user: dict, ip: str | None = None) -> dict:
    name = str(body.get("name", "")).strip()
    if not 2 <= len(name) <= 60:
        raise ValueError("任务名称需为 2~60 个字符")
    now = iso_now()
    mission_id = f"MIS-DRAFT-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2).upper()}"
    mission = {
        "id": mission_id, "name": name,
        "type": body.get("type", "巡检"),
        "device_id": body.get("device_id", "UNASSIGNED"),
        "route_id": body.get("route_id", "UNASSIGNED"),
        "scheduled_at": body.get("scheduled_at") or None,
        "notes": str(body.get("notes", "")).strip()[:1000],
        "status": "DRAFT_LOCAL", "status_label": "MySQL 草稿 · 未下发",
        "origin": "MYSQL_DRAFT", "created_at": now,
        "created_by": user["id"], "dispatch_enabled": False,
        "notice": "仅保存任务草稿；未连接调度器或飞控，不会执行起飞。",
    }
    with transaction(conn):
        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO mission_draft "
                "(id,name,mission_type,device_id,route_id,scheduled_at,notes,status,"
                "status_label,origin,created_at,created_by,payload_json) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (mission_id, name, mission["type"], mission["device_id"],
                 mission["route_id"], mission["scheduled_at"], mission["notes"],
                 mission["status"], mission["status_label"], mission["origin"],
                 now, user["id"], json.dumps(mission, ensure_ascii=False)),
            )
        from .auth import audit
        audit(conn, user=user, action="MISSION_CREATE", object_type="MISSION",
              object_id=mission_id, result="SUCCESS", ip=ip, detail={"name": name})
    return mission


def list_missions(conn) -> list[dict]:
    with conn.cursor() as cursor:
        cursor.execute("SELECT * FROM mission_draft ORDER BY created_at,id")
        return [mission_from_row(row) for row in cursor.fetchall()]


def validate_waypoints(waypoints) -> list[dict]:
    if not isinstance(waypoints, list) or not 2 <= len(waypoints) <= 200:
        raise ValueError("每条本地航线需包含 2~200 个航点")
    result = []
    for index, point in enumerate(waypoints):
        if not isinstance(point, dict):
            raise ValueError("航点格式错误")
        values = []
        for key in ("x", "y", "z"):
            try:
                value = float(point.get(key))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"航点 {index + 1} 的 {key} 必须是数字") from exc
            if not (-10000 <= value <= 10000):
                raise ValueError("航点坐标超出本机演示范围")
            values.append(value)
        result.append({
            "name": str(point.get("name", f"WP{index + 1:02d}"))[:40],
            "x": values[0], "y": values[1], "z": values[2],
            "hold_s": min(300, max(0, float(point.get("hold_s", 2)))),
        })
    return result


def route_from_row(row: dict) -> dict:
    return {
        "id": row["id"], "name": row["name"], "origin": "MYSQL_DRAFT",
        "frame": row.get("frame"), "altitude_m": row.get("altitude_m"),
        "notice": row.get("notice"),
        "waypoints": _loads(row.get("waypoints_json"), []),
        "editable": bool(row.get("editable", 1)),
        "dispatch_enabled": bool(row.get("dispatch_enabled", 0)),
        "created_at": row.get("created_at"), "created_by": row.get("created_by"),
    }


def create_route(conn, *, body: dict, user: dict, ip: str | None = None) -> dict:
    name = str(body.get("name", "")).strip()
    if not 2 <= len(name) <= 60:
        raise ValueError("航线名称需为 2~60 个字符")
    waypoints = validate_waypoints(body.get("waypoints"))
    route_id = f"RTE-LOCAL-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2).upper()}"
    now = iso_now()
    notice = "本地演示坐标，未与 UTM、真实 DEM、home 或起飞点配准；不可直接用于飞行。"
    with transaction(conn):
        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO route_draft "
                "(id,name,frame,altitude_m,waypoints_json,notice,editable,"
                "dispatch_enabled,created_at,created_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,1,0,%s,%s)",
                (route_id, name, "local_demo_cartesian",
                 float(body.get("altitude_m", 5)),
                 json.dumps(waypoints, ensure_ascii=False), notice, now, user["id"]),
            )
        from .auth import audit
        audit(conn, user=user, action="ROUTE_CREATE", object_type="ROUTE",
              object_id=route_id, result="SUCCESS", ip=ip,
              detail={"name": name, "waypoint_count": len(waypoints)})
    return {
        "id": route_id, "name": name, "origin": "MYSQL_DRAFT",
        "frame": "local_demo_cartesian", "altitude_m": float(body.get("altitude_m", 5)),
        "notice": notice, "waypoints": waypoints, "editable": True,
        "dispatch_enabled": False, "created_at": now, "created_by": user["id"],
    }


def list_routes(conn) -> list[dict]:
    with conn.cursor() as cursor:
        cursor.execute("SELECT * FROM route_draft ORDER BY created_at,id")
        return [route_from_row(row) for row in cursor.fetchall()]
