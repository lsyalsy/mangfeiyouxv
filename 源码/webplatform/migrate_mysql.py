#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将旧 SQLite 果园库和 platform/runtime JSON/JSONL 一次性迁入 MySQL。

安全性：
- 旧 SQLite 以 URI ``mode=ro`` 打开，源文件不会被写入；
- 不 DROP、不清空目标表，不覆盖已存在且可能已被用户修改的记录；
- 同一源文件 sha256 的成功迁移幂等跳过；
- 迁移后逐表比较行数、主键和关键字段，差异返回非零退出码。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .db import (
    CORE_TABLES,
    DatabaseError,
    MySQLConfig,
    connect,
    initialize_schema,
    table_counts,
)

CORE_COLUMNS: dict[str, tuple[str, ...]] = {
    "plot": ("plot_id", "name", "area_mu", "dem_source", "lon", "lat",
             "slope_mean_deg", "slope_max_deg", "row_spacing_m", "tree_spacing_m",
             "tree_count", "block_size"),
    "tree": ("tree_id", "plot_id", "row_no", "col_no", "x", "y", "z", "height_m",
             "crown_diam_m", "crown_volume_m3", "canopy_density", "health_class",
             "block_id", "mesh_lod", "updated_at"),
    "obstacle": ("obstacle_id", "plot_id", "type", "x", "y", "z_top", "radius_m",
                 "clearance_m", "source"),
    "event": ("event_id", "plot_id", "tree_id", "x", "y", "z", "category", "severity",
              "truth_label", "evidence_img", "trigger_radius_m", "trigger_window",
              "disposal", "action", "status", "seed", "lib_version", "source_group"),
    "node": ("node_id", "plot_id", "type", "x", "y", "z_agl_m", "layer", "capacity",
             "service_time_s"),
    "edge": ("edge_id", "graph_id", "from_node", "to_node", "length_m", "heading_deg",
             "layer", "direction", "capacity", "min_interval_s", "alt_min_m",
             "alt_max_m", "geometry", "status"),
    "task": ("task_id", "type", "plot_id", "target_ref", "window_start", "window_end",
             "priority", "demand_battery_pct", "demand_payload_l", "service_time_s",
             "required_layer", "status"),
    "assignment": ("schedule_id", "task_id", "uav_id", "seq", "planned_start",
                   "planned_end", "route_edges", "status"),
    "occupancy": ("schedule_id", "edge_id", "slice_index", "t_start", "t_end", "uav_id"),
    "metric_result": ("run_id", "metric_code", "value", "target", "unit", "pass",
                      "evidence_path"),
}
PRIMARY_KEYS = {
    "plot": ("plot_id",), "tree": ("plot_id", "tree_id"),
    "obstacle": ("plot_id", "obstacle_id"), "event": ("plot_id", "event_id"),
    "node": ("node_id",), "edge": ("edge_id",), "task": ("task_id",),
    "assignment": ("schedule_id", "task_id"),
    "occupancy": ("schedule_id", "edge_id", "slice_index"),
    "metric_result": ("run_id", "metric_code"),
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path, default):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return default if value is None else value
    except FileNotFoundError:
        return default


def open_legacy_sqlite(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise DatabaseError(f"旧 SQLite 不存在：{path}")
    uri = path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def _insert_ignore(conn, table: str, columns: Sequence[str], rows: Iterable[dict]) -> int:
    rows = list(rows)
    if not rows:
        return 0
    placeholders = ",".join(["%s"] * len(columns))
    sql = (
        f"INSERT IGNORE INTO `{table}` ({','.join(f'`{c}`' for c in columns)}) "
        f"VALUES ({placeholders})"
    )
    with conn.cursor() as cursor:
        affected = cursor.executemany(sql, [[row.get(c) for c in columns] for row in rows])
        return int(cursor.rowcount if cursor.rowcount is not None else affected)


def migrate_core(conn, legacy: sqlite3.Connection) -> dict[str, int]:
    inserted = {}
    for table in CORE_TABLES:
        available = _columns(legacy, table)
        if not available:
            inserted[table] = 0
            continue
        columns = [c for c in CORE_COLUMNS[table] if c in available]
        # MySQL 新增的必填列给迁移默认值，不伪造来源分组。
        rows = []
        for raw in legacy.execute(f'SELECT * FROM "{table}"'):
            row = {key: raw[key] for key in raw.keys()}
            if table == "plot":
                row.setdefault("block_size", 8)
                row.setdefault("data_origin", "LEGACY_SQLITE_IMPORT")
            if table == "event":
                row.setdefault("status", "PENDING")
            rows.append(row)
        if table == "plot":
            columns += [c for c in ("data_origin",) if c not in columns]
        if table == "event" and "status" not in columns:
            columns.append("status")
        if table == "event" and "source_group" not in columns:
            columns.append("source_group")
            for row in rows:
                row["source_group"] = "LEGACY_SQLITE_IMPORT"
        inserted[table] = _insert_ignore(conn, table, columns, rows)
    return inserted


def _json_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def migrate_runtime(conn, runtime_dir: Path, *, allow_existing: bool = False) -> dict[str, int]:
    inserted = {"device": 0, "telemetry": 0, "event_review": 0,
                "mission_draft": 0, "route_draft": 0}
    # 每个实际源记录都登记稳定键与期望字段，迁移后逐项回查。
    expected: dict[str, list[dict[str, Any]]] = {
        key: [] for key in ("device", "telemetry", "event_review",
                            "mission_draft", "route_draft")
    }

    def expect(kind: str, key: str, values: dict[str, Any], *,
               allow_missing: bool = False, lookup_value: str | None = None) -> None:
        expected[kind].append({"key": key, "values": values,
                               "allow_missing": allow_missing,
                               "lookup_value": lookup_value})

    def ledger_key(kind: str, source_key: str) -> str:
        # 不同业务表可能出现相同旧 ID，必须用表名命名空间避免台账互相覆盖。
        return f"{kind}:{source_key}"

    def ledger_known(kind: str, source_key: str) -> bool:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM migration_item "
                "WHERE source_kind='RUNTIME_JSON' AND source_key=%s",
                (ledger_key(kind, source_key),),
            )
            return cursor.fetchone() is not None

    def mark_seen(kind: str, source_key: str) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO migration_item "
                "(source_kind,source_key,target_table,first_migrated_at,last_seen_at) "
                "VALUES ('RUNTIME_JSON',%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE last_seen_at=VALUES(last_seen_at)",
                (ledger_key(kind, source_key), kind, now, now),
            )

    devices = read_json(runtime_dir / "devices.json", []) or []
    if not isinstance(devices, list):
        raise DatabaseError("runtime/devices.json 必须是数组")
    for index, item in enumerate(devices):
        if not isinstance(item, dict) or not item.get("id"):
            raise DatabaseError(f"devices.json[{index}] 缺少有效 id；拒绝静默跳过")
        device_id = str(item["id"])
        source_key = f"legacy:{device_id}"
        with conn.cursor() as cursor:
            cursor.execute("SELECT id FROM device WHERE source_key=%s", (source_key,))
            if cursor.fetchone():
                if not allow_existing:
                    raise DatabaseError(f"设备来源键已存在，首次迁移拒绝覆盖/跳过：{source_key}")
                expect("device", source_key, {
                    "id": device_id, "dtype": item.get("type") or "sensor",
                    "protocol": item.get("protocol") or "HTTP",
                    "token_hash": item.get("token_hash") or "",
                })
                mark_seen("device", source_key)
                continue
            cursor.execute("SELECT id FROM device WHERE id=%s", (device_id,))
            if cursor.fetchone():
                raise DatabaseError(f"设备 ID 与现有中心库冲突：{device_id}")
        created = item.get("created_at") or datetime.now(timezone.utc).isoformat(timespec="seconds")
        last_seen = item.get("last_seen_at")
        latest = item.get("latest") or {}
        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO device "
                "(id,name,dtype,model,protocol,location,created_at,token_hash,token_prefix,"
                "last_seen_at,telemetry_count,latest_json,ingest_enabled,adapter_status,"
                "source,source_key) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,"
                "'LEGACY_JSON',%s)",
                (device_id, str(item.get("name") or device_id)[:80],
                 item.get("type") or "sensor", item.get("model"),
                 item.get("protocol") or "HTTP", item.get("location"), created,
                 item.get("token_hash") or "", item.get("token_prefix"),
                 last_seen, _json_text(latest),
                 1 if item.get("ingest_enabled", item.get("protocol") == "HTTP") else 0,
                 item.get("adapter_status"), source_key),
            )
        expect("device", source_key, {
            "id": device_id, "name": str(item.get("name") or device_id)[:80],
            "dtype": item.get("type") or "sensor",
            "protocol": item.get("protocol") or "HTTP",
            "token_hash": item.get("token_hash") or "",
        })
        mark_seen("device", source_key)
        inserted["device"] += 1

    telemetry_dir = runtime_dir / "telemetry"
    if telemetry_dir.is_dir():
        for path in sorted(telemetry_dir.glob("*.jsonl")):
            device_id = path.stem
            with conn.cursor() as cursor:
                cursor.execute("SELECT created_at FROM device WHERE id=%s", (device_id,))
                device_row = cursor.fetchone()
                if device_row is None:
                    raise DatabaseError(f"遥测文件对应设备不存在：{device_id}")
                fallback_received = device_row.get("created_at") or datetime.now(
                    timezone.utc).isoformat(timespec="seconds")
            for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise DatabaseError(f"{path.name}:{line_number} 遥测记录必须是对象")
                source_key = f"legacy:{path.name}:{line_number}"
                payload = record.get("payload", record)
                received_at = record.get("received_at") or fallback_received
                with conn.cursor() as cursor:
                    cursor.execute(
                        "INSERT IGNORE INTO telemetry "
                        "(device_id,received_at,remote,payload_json,source_key) "
                        "SELECT %s,%s,%s,%s,%s FROM DUAL WHERE NOT EXISTS "
                        "(SELECT 1 FROM telemetry WHERE device_id=%s AND source_key=%s)",
                        (device_id, received_at,
                         record.get("remote"), _json_text(payload),
                         source_key, device_id, source_key),
                    )
                    if cursor.rowcount:
                        inserted["telemetry"] += 1
                expect("telemetry", source_key, {
                    "device_id": device_id, "received_at": received_at,
                    "payload_json": _json_text(payload),
                })
                mark_seen("telemetry", source_key)
            with conn.cursor() as cursor:
                cursor.execute(
                    "UPDATE device d SET telemetry_count="
                    "(SELECT COUNT(*) FROM telemetry t WHERE t.device_id=d.id), "
                    "last_seen_at=COALESCE((SELECT MAX(received_at) FROM telemetry t "
                    "WHERE t.device_id=d.id),d.last_seen_at) WHERE d.id=%s",
                    (device_id,),
                )

    reviews = read_json(runtime_dir / "event_reviews.json", {}) or {}
    if not isinstance(reviews, dict):
        raise DatabaseError("runtime/event_reviews.json 必须是对象")
    if isinstance(reviews, dict):
        for key, item in reviews.items():
            if not isinstance(item, dict):
                raise DatabaseError(f"复核记录 {key} 必须是对象")
            parts = str(key).split(":", 1)
            group_no = int(parts[0][1:]) if parts and parts[0].startswith("g") else 0
            event_id = parts[1] if len(parts) == 2 else str(key)
            source_key = f"legacy:{key}"
            # 台账与业务行在同一事务提交。known=True 且业务行现已不存在，
            # 才允许把缺失解释为“迁移后被删除”；新键或回滚后的键必须插入。
            known = ledger_known("event_review", source_key)
            identity = {
                "review_key": key, "group_no": group_no, "event_id": event_id,
            }
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM event_review WHERE review_key=%s OR source_key=%s",
                    (key, source_key),
                )
                existing = cursor.fetchone()
                if existing:
                    if not allow_existing:
                        raise DatabaseError(f"复核键已存在，首次迁移拒绝静默跳过：{key}")
                    # 已存在复核可能被用户修改；只验证身份，不回写旧备注。
                    expect("event_review", source_key, identity, allow_missing=known,
                           lookup_value=key)
                    mark_seen("event_review", source_key)
                    continue
                if known:
                    expect("event_review", source_key, identity, allow_missing=True,
                           lookup_value=key)
                    mark_seen("event_review", source_key)
                    continue
                cursor.execute(
                    "INSERT INTO event_review "
                    "(review_key,group_no,event_id,status,note,reviewed_at,reviewer_name,source_key) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    (key, group_no, event_id, item.get("status") or "REVIEWED",
                     item.get("note"), item.get("reviewed_at") or
                     datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     item.get("reviewer") or "旧版本机用户", source_key),
                )
            expect("event_review", source_key, {
                **identity,
                "status": item.get("status") or "REVIEWED",
                "note": item.get("note"),
                "reviewer_name": item.get("reviewer") or "旧版本机用户",
            }, lookup_value=key)
            mark_seen("event_review", source_key)
            inserted["event_review"] += 1

    missions = read_json(runtime_dir / "missions.json", []) or []
    if not isinstance(missions, list):
        raise DatabaseError("runtime/missions.json 必须是数组")
    for index, item in enumerate(missions):
        if not isinstance(item, dict) or not item.get("id"):
            raise DatabaseError(f"missions.json[{index}] 缺少有效 id")
        mission_id = str(item["id"])
        source_key = f"legacy:{mission_id}"
        with conn.cursor() as cursor:
            cursor.execute("SELECT id FROM mission_draft WHERE id=%s OR source_key=%s",
                           (mission_id, source_key))
            if cursor.fetchone():
                if not allow_existing:
                    raise DatabaseError(f"任务 ID/来源键已存在，首次迁移拒绝跳过：{mission_id}")
                expect("mission_draft", source_key, {"id": mission_id})
                mark_seen("mission_draft", source_key)
                continue
            cursor.execute(
                "INSERT INTO mission_draft "
                "(id,name,mission_type,device_id,route_id,scheduled_at,notes,status,"
                "status_label,origin,created_at,payload_json,source_key) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'LEGACY_JSON',%s,%s,%s)",
                (mission_id, item.get("name") or mission_id, item.get("type"),
                 item.get("device_id"), item.get("route_id"), item.get("scheduled_at"),
                 item.get("notes"), item.get("status") or "DRAFT_LOCAL",
                 item.get("status_label"), item.get("created_at") or
                 datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 _json_text(item), source_key),
            )
        expect("mission_draft", source_key, {
            "id": mission_id, "name": item.get("name") or mission_id,
            "mission_type": item.get("type"),
            "device_id": item.get("device_id"), "route_id": item.get("route_id"),
            "notes": item.get("notes"), "payload_json": _json_text(item),
        })
        mark_seen("mission_draft", source_key)
        inserted["mission_draft"] += 1

    routes = read_json(runtime_dir / "routes.json", []) or []
    if not isinstance(routes, list):
        raise DatabaseError("runtime/routes.json 必须是数组")
    for index, item in enumerate(routes):
        if not isinstance(item, dict) or not item.get("id"):
            raise DatabaseError(f"routes.json[{index}] 缺少有效 id")
        route_id = str(item["id"])
        source_key = f"legacy:{route_id}"
        waypoints = item.get("waypoints") or []
        with conn.cursor() as cursor:
            cursor.execute("SELECT id FROM route_draft WHERE id=%s OR source_key=%s",
                           (route_id, source_key))
            if cursor.fetchone():
                if not allow_existing:
                    raise DatabaseError(f"航线 ID/来源键已存在，首次迁移拒绝跳过：{route_id}")
                expect("route_draft", source_key, {"id": route_id})
                mark_seen("route_draft", source_key)
                continue
            cursor.execute(
                "INSERT INTO route_draft "
                "(id,name,frame,altitude_m,waypoints_json,notice,editable,"
                "dispatch_enabled,created_at,source_key) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s)",
                (route_id, item.get("name") or route_id, item.get("frame"),
                 item.get("altitude_m"), _json_text(waypoints), item.get("notice"),
                 1 if item.get("editable", True) else 0,
                 item.get("created_at") or datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 source_key),
            )
        expect("route_draft", source_key, {
            "id": route_id, "name": item.get("name") or route_id,
            "frame": item.get("frame"), "altitude_m": item.get("altitude_m"),
            "waypoints_json": _json_text(waypoints), "notice": item.get("notice"),
        })
        mark_seen("route_draft", source_key)
        inserted["route_draft"] += 1
    return inserted, expected


def verify_runtime(conn, expected: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """按 source_key 回查每个源记录；只比较迁移时应保留的字段。"""
    details = {}
    differences = []
    with conn.cursor() as cursor:
        for kind, records in expected.items():
            # 稳定来源键必须唯一，否则无法证明迁移记录一一对应。
            seen_keys = set()
            duplicate_keys = []
            for item in records:
                if item["key"] in seen_keys:
                    duplicate_keys.append(item["key"])
                seen_keys.add(item["key"])
            if duplicate_keys:
                differences.append({"table": kind, "duplicate_source_keys": duplicate_keys[:20]})
            keys = [item["key"] for item in records]
            missing = []
            deleted_after_migration = []
            changed = []
            ledger_missing = []
            if keys:
                placeholders = ",".join(["%s"] * len(keys))
                cursor.execute(
                    f"SELECT * FROM `{kind}` WHERE source_key IN ({placeholders})", keys)
                rows = {row["source_key"]: row for row in cursor.fetchall()}
                if kind == "event_review":
                    review_keys = [item["lookup_value"] for item in records
                                   if item.get("lookup_value")]
                    if review_keys:
                        review_placeholders = ",".join(["%s"] * len(review_keys))
                        cursor.execute(
                            "SELECT * FROM event_review WHERE review_key "
                            f"IN ({review_placeholders})", review_keys)
                        for row in cursor.fetchall():
                            rows.setdefault(row["review_key"], row)
                cursor.execute(
                    "SELECT source_key FROM migration_item "
                    "WHERE source_kind='RUNTIME_JSON' AND target_table=%s "
                    f"AND source_key IN ({placeholders})",
                    (kind, *[f"{kind}:{key}" for key in keys]),
                )
                registered = {row["source_key"] for row in cursor.fetchall()}
                for item in records:
                    if f"{kind}:{item['key']}" not in registered:
                        ledger_missing.append(item["key"])
                    row_key = item.get("lookup_value") or item["key"]
                    row = rows.get(item["key"])
                    if row is None and row_key != item["key"]:
                        row = rows.get(row_key)
                    if row is None:
                        if item.get("allow_missing"):
                            deleted_after_migration.append(item["key"])
                        else:
                            missing.append(item["key"])
                        continue
                    for column, old in item["values"].items():
                        new = row.get(column)
                        if old is None and new is None:
                            continue
                        if isinstance(old, (int, float)) and isinstance(new, (int, float)):
                            same = abs(float(old) - float(new)) <= 1e-8 * max(1.0, abs(float(old)))
                        else:
                            same = str(old) == str(new)
                        if not same:
                            changed.append({"source_key": item["key"], "column": column,
                                            "source": old, "target": new})
                            break
            details[kind] = {
                "source": len(records), "present": len(records) - len(missing)
                - len(deleted_after_migration), "missing": len(missing),
                "deleted_after_migration": len(deleted_after_migration),
                "ledger_missing": len(ledger_missing), "changed": len(changed),
            }
            if missing or changed or ledger_missing:
                differences.append({"table": kind, "missing": missing[:20],
                                    "ledger_missing": ledger_missing[:20],
                                    "changed": changed[:20]})
    return {"passed": not differences, "tables": details, "differences": differences}


def verify_core(conn, legacy: sqlite3.Connection) -> dict[str, Any]:
    differences = []
    details = {}
    with conn.cursor() as cursor:
        for table in CORE_TABLES:
            available = _columns(legacy, table)
            if not available:
                details[table] = {"source": 0, "target": 0, "missing": 0}
                continue
            source_rows = list(legacy.execute(f'SELECT * FROM "{table}"'))
            pk = PRIMARY_KEYS[table]
            missing_columns = [key for key in pk if key not in available]
            if missing_columns:
                raise DatabaseError(f"旧表 {table} 缺少主键列 {missing_columns}")
            source_keys = {tuple(row[key] for key in pk) for row in source_rows}
            cursor.execute(f"SELECT * FROM `{table}`")
            target_rows = cursor.fetchall()
            target_by_key = {tuple(row[key] for key in pk): row for row in target_rows}
            missing = source_keys - set(target_by_key)
            changed = []
            for row in source_rows:
                key = tuple(row[column] for column in pk)
                target = target_by_key.get(key)
                if target is None:
                    continue
                for column in CORE_COLUMNS[table]:
                    if column not in available or column not in target:
                        continue
                    old = row[column]
                    new = target[column]
                    if old is None and new is None:
                        continue
                    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
                        same = abs(float(old) - float(new)) <= 1e-8 * max(1.0, abs(float(old)))
                    else:
                        same = str(old) == str(new)
                    if not same:
                        changed.append({"key": key, "column": column,
                                        "source": old, "target": new})
                        break
            details[table] = {
                "source": len(source_rows), "target": len(target_rows),
                "missing": len(missing), "changed": len(changed),
            }
            if missing or changed:
                differences.append({"table": table, "missing": sorted(map(str, missing))[:20],
                                     "changed": changed[:20]})
    return {"passed": not differences, "tables": details, "differences": differences}


def record_migration(conn, source_kind: str, source_path: str, digest: str,
                      status: str, report: dict) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with conn.cursor() as cursor:
        cursor.execute(
            "INSERT INTO migration_run "
            "(source_kind,source_path,source_sha256,status,started_at,finished_at,report_json) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) "
            "ON DUPLICATE KEY UPDATE status=VALUES(status),finished_at=VALUES(finished_at),"
            "report_json=VALUES(report_json)",
            (source_kind, source_path[:512], digest, status, now, now,
             json.dumps(report, ensure_ascii=False, default=str)),
        )
    conn.commit()


def migrate(sqlite_path: Path | None, runtime_dir: Path | None,
            config: MySQLConfig, report_path: Path | None = None,
            *, force_verify: bool = False, init_schema: bool = False) -> dict:
    if sqlite_path is None and runtime_dir is None:
        raise DatabaseError("至少提供 --sqlite 或 --runtime-dir")
    conn = connect(config)
    legacy = None
    report: dict[str, Any] = {
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mysql": config.public_dict(), "sources": {}, "inserted": {},
    }
    try:
        if init_schema:
            initialize_schema(conn)
        else:
            from .db import verify_core_database
            schema = verify_core_database(conn)
            if not schema["ok"]:
                raise DatabaseError(
                    "目标 Schema 未初始化或约束不完整；请先用 DDL 管理员执行 "
                    "webplatform.manage init-db，或显式加 --init-schema")
        if sqlite_path:
            digest = sha256_file(sqlite_path)
            report["sources"]["sqlite"] = {"path": str(sqlite_path), "sha256": digest}
            with conn.cursor() as cursor:
                # 同一文件成功迁移后，重复执行不覆盖后续业务修改。
                cursor.execute(
                    "SELECT status,report_json FROM migration_run "
                    "WHERE source_kind='SQLITE_ORCHARD' AND source_sha256=%s", (digest,))
                previous = cursor.fetchone()
            already = bool(previous and previous["status"] == "PASSED" and not force_verify)
            report["already_migrated"] = already
            if already:
                report["status"] = "ALREADY_MIGRATED"
            else:
                legacy = open_legacy_sqlite(sqlite_path)
                with conn.cursor() as cursor:
                    cursor.execute("SELECT COUNT(*) AS n FROM app_user")
                    if int(cursor.fetchone()["n"]) == 0:
                        raise DatabaseError("请先创建管理员，再迁移；避免设备/用户关系失去管理入口")
                inserted = migrate_core(conn, legacy)
                conn.commit()
                verification = verify_core(conn, legacy)
                report["core_verification"] = verification
                report["inserted"]["core"] = inserted
                if not verification["passed"]:
                    record_migration(conn, "SQLITE_ORCHARD", str(sqlite_path), digest,
                                      "FAILED", report)
                    raise DatabaseError("迁移核验发现缺失或字段差异，详见报告")
                record_migration(conn, "SQLITE_ORCHARD", str(sqlite_path), digest,
                                 "PASSED", report)
        if runtime_dir:
            # 目录内容可能变化，逐文件 sha256 用于报告；记录稳定来源键保证幂等。
            files = sorted(p for p in runtime_dir.rglob("*") if p.is_file()
                           and p.suffix in {".json", ".jsonl"})
            digest = hashlib.sha256()
            source_hashes = {}
            for path in files:
                file_hash = sha256_file(path)
                source_hashes[str(path.relative_to(runtime_dir))] = file_hash
                digest.update(str(path.relative_to(runtime_dir)).encode("utf-8"))
                digest.update(file_hash.encode("ascii"))
            runtime_digest = digest.hexdigest()
            report["sources"]["runtime"] = {
                "path": str(runtime_dir), "sha256": runtime_digest, "files": source_hashes,
            }
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) AS n FROM migration_run "
                    "WHERE source_kind='RUNTIME_JSON' "
                    "AND (status='PASSED' OR source_sha256=%s)",
                    (runtime_digest,))
                resume_or_rerun = int(cursor.fetchone()["n"]) > 0
            # 先登记 RUNNING；即使后续失败，同一批文件重试也可续跑。
            record_migration(conn, "RUNTIME_JSON", str(runtime_dir), runtime_digest,
                             "RUNNING", report)
            inserted, expected_runtime = migrate_runtime(
                conn, runtime_dir, allow_existing=resume_or_rerun)
            conn.commit()
            runtime_verification = verify_runtime(conn, expected_runtime)
            report["inserted"]["runtime"] = inserted
            report["runtime_verification"] = runtime_verification
            if not runtime_verification["passed"]:
                record_migration(conn, "RUNTIME_JSON", str(runtime_dir), runtime_digest,
                                 "FAILED", report)
                raise DatabaseError("runtime 迁移核验存在缺失或字段差异，详见报告")
            record_migration(conn, "RUNTIME_JSON", str(runtime_dir), runtime_digest,
                             "PASSED", report)
        report["counts"] = table_counts(conn)
        report["passed"] = True
        report["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return report
    except Exception:
        conn.rollback()
        raise
    finally:
        if legacy is not None:
            legacy.close()
        conn.close()
        if report_path is not None:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                              default=str) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="旧 SQLite/JSON 数据迁入 MySQL（只读旧文件）")
    parser.add_argument("--sqlite", type=Path)
    parser.add_argument("--runtime-dir", type=Path)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--force-verify", action="store_true",
                        help="已成功迁移的同一 SQLite 也重新核验；仍不覆盖已有记录")
    parser.add_argument("--init-schema", action="store_true",
                        help="允许当前连接执行幂等 DDL；普通 DML 账号不要使用")
    args = parser.parse_args(argv)
    try:
        report = migrate(args.sqlite, args.runtime_dir, MySQLConfig.from_env(),
                         args.report, force_verify=args.force_verify,
                         init_schema=args.init_schema)
    except Exception as exc:
        print(json.dumps({"passed": False, "error": str(exc)}, ensure_ascii=False, indent=2),
              file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
