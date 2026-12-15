#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""果园核心数据的 MySQL 仓储。

旧版 SQLite 读取只存在于 ``webplatform.migrate_mysql``。本模块不打开场景
目录下的 ``orchard.db``，也不在 MySQL 不可用时回退到本地文件。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Sequence

import pymysql
from pymysql.err import IntegrityError

from webplatform.db import (
    CORE_TABLES,
    DatabaseError,
    MySQLConfig,
    connect,
    extract_schema_sql,
    initialize_schema,
    table_counts,
    transaction,
    verify_core_database,
)
from .orchard_layout import TREE_FIELDS, read_trees_csv

EVENT_FIELDS = (
    "event_id", "plot_id", "tree_id", "x", "y", "z",
    "category", "severity", "truth_label", "evidence_img",
    "trigger_radius_m", "trigger_window", "disposal", "action", "status",
    "seed", "lib_version",
)

__all__ = [
    "CORE_TABLES", "EVENT_FIELDS", "DatabaseError", "IntegrityError",
    "MissingTreeError", "connect_database", "initialize_database",
    "extract_schema_sql", "import_plot", "upsert_plot", "replace_plot_content",
    "import_trees", "import_obstacles", "read_event_sources", "import_events",
    "verify_database", "table_counts",
]


class MissingTreeError(DatabaseError):
    """strict 事件导入中存在数据库无法寻址的 tree_id。"""

    def __init__(self, count: int, examples: Sequence[str]):
        self.count = count
        self.examples = list(examples)
        super().__init__(
            f"{count} 条事件引用了不存在的 tree_id；示例：{self.examples[:5]}"
        )


def connect_database(config: MySQLConfig | None = None):
    """打开 MySQL 连接；调用方负责 close 和事务提交。"""
    return connect(config)


def initialize_database(
    config: MySQLConfig | None = None,
    schema_path: str | Path | None = None,
    *,
    overwrite: bool = False,
    create_schema: bool = True,
):
    """连接中心库；``create_schema=True`` 时幂等建表。

    Web/场景的 DML 运行账号应使用 ``create_schema=False``，前提是管理员已执行
    ``webplatform.manage init-db``。``overwrite`` 永远不允许。
    """
    if overwrite:
        raise DatabaseError("MySQL 中心库不支持 overwrite；请使用显式地块更新策略")
    conn = connect_database(config)
    try:
        if create_schema:
            initialize_schema(conn, schema_path)
        else:
            report = verify_core_database(conn)
            if not report["ok"]:
                raise DatabaseError(
                    "MySQL Schema 未初始化或约束不完整；请由具备 DDL 权限的管理员先执行 "
                    "webplatform.manage init-db，或检查 missing_foreign_keys/missing_unique_keys")
    except Exception:
        conn.close()
        raise
    return conn


def import_plot(connection, plot: dict) -> None:
    """插入地块；重复 plot_id 由主键拒绝，避免无意覆盖。"""
    fields = (
        "plot_id", "name", "area_mu", "dem_source", "lon", "lat",
        "slope_mean_deg", "slope_max_deg", "row_spacing_m",
        "tree_spacing_m", "tree_count", "block_size", "data_origin",
        "scene_key", "updated_at",
    )
    row = {key: plot.get(key) for key in fields}
    if not row.get("data_origin"):
        row["data_origin"] = (
            "SYNTHETIC_TEST" if row.get("dem_source") == "SYNTHETIC_TEST" else None
        )
    missing = [key for key in ("plot_id", "name", "area_mu", "dem_source")
               if row.get(key) is None]
    if missing:
        raise DatabaseError(f"plot 缺少必填字段：{missing}")
    placeholders = ",".join(["%s"] * len(fields))
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO plot ({','.join(fields)}) VALUES ({placeholders})",
            [row[key] for key in fields],
        )


def upsert_plot(connection, plot: dict) -> None:
    """更新同一 plot_id 的场景元数据；不删除其他地块。"""
    fields = (
        "name", "area_mu", "dem_source", "lon", "lat",
        "slope_mean_deg", "slope_max_deg", "row_spacing_m",
        "tree_spacing_m", "tree_count", "block_size", "data_origin",
        "scene_key", "updated_at",
    )
    row = {key: plot.get(key) for key in fields}
    if not row.get("data_origin"):
        row["data_origin"] = (
            "SYNTHETIC_TEST" if row.get("dem_source") == "SYNTHETIC_TEST" else None
        )
    missing = [key for key in ("plot_id", "name", "area_mu", "dem_source")
               if plot.get(key) is None]
    if missing:
        raise DatabaseError(f"plot 缺少必填字段：{missing}")
    assignments = ",".join(f"{key}=VALUES({key})" for key in fields)
    insert_fields = ("plot_id", *fields)
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO plot ({','.join(insert_fields)}) "
            f"VALUES ({','.join(['%s'] * len(insert_fields))}) "
            f"ON DUPLICATE KEY UPDATE {assignments}",
            [plot.get("plot_id"), *[row[key] for key in fields]],
        )


def replace_plot_content(connection, plot_id: str) -> None:
    """清空指定地块的树、障碍和事件，供同场景显式重建。

    只按 plot_id 删除；不触碰用户、设备、任务草稿、其他地块或其他核心表。
    若其他表通过外键引用该地，数据库会阻止删除而不是级联破坏。
    """
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM event WHERE plot_id=%s", (plot_id,))
        cursor.execute("DELETE FROM obstacle WHERE plot_id=%s", (plot_id,))
        cursor.execute("DELETE FROM tree WHERE plot_id=%s", (plot_id,))


def import_trees(
    connection,
    trees: Iterable[dict] | str | Path,
    *,
    plot_id: str = "P01",
    updated_at: str = "2026-12-06T00:00:00",
) -> int:
    """批量导入树行；非法行触发 MySQL 约束错误，由调用方事务回滚。"""
    if isinstance(trees, (str, Path)):
        rows = read_trees_csv(trees)
    else:
        rows = [dict(row) for row in trees]
    if not rows:
        raise DatabaseError("没有可导入的树木记录")
    sql = (
        f"INSERT INTO tree ({','.join(TREE_FIELDS)}) "
        f"VALUES ({','.join(['%s'] * len(TREE_FIELDS))})"
    )
    values = []
    for row in rows:
        normalized = dict(row)
        normalized["plot_id"] = normalized.get("plot_id") or plot_id
        normalized["updated_at"] = normalized.get("updated_at") or updated_at
        values.append([normalized.get(key) for key in TREE_FIELDS])
    with connection.cursor() as cursor:
        cursor.executemany(sql, values)
    return len(values)


def import_obstacles(connection, obstacles: Iterable[dict]) -> int:
    fields = (
        "obstacle_id", "plot_id", "type", "x", "y", "z_top",
        "radius_m", "clearance_m", "source",
    )
    rows = [dict(row) for row in obstacles]
    if not rows:
        return 0
    sql = (
        f"INSERT INTO obstacle ({','.join(fields)}) "
        f"VALUES ({','.join(['%s'] * len(fields))})"
    )
    with connection.cursor() as cursor:
        cursor.executemany(sql, [[row.get(key) for key in fields] for row in rows])
    return len(rows)


def _load_event_file(path: Path) -> tuple[dict, list[dict]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise DatabaseError(f"事件 JSON 顶层必须是对象：{path}")
    events = payload.get("events")
    if not isinstance(events, list):
        raise DatabaseError(f"事件 JSON 缺少 events 数组：{path}")
    return payload, events


def read_event_sources(source: str | Path) -> list[tuple[dict, list[dict], Path]]:
    """读取单事件 JSON 或 manifest，并展开 groups 中全部事件文件。"""
    path = Path(source)
    if not path.is_file():
        raise DatabaseError(f"事件输入不存在：{path}")
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise DatabaseError(f"事件输入顶层必须是对象：{path}")
    if isinstance(payload.get("events"), list):
        return [(payload, payload["events"], path)]

    groups = payload.get("groups")
    if not isinstance(groups, list):
        raise DatabaseError("事件输入既不是单组 events JSON，也不是含 groups 的 manifest")
    result = []
    for index, group in enumerate(groups):
        if not isinstance(group, dict):
            raise DatabaseError(f"manifest groups[{index}] 必须是对象")
        reference = group.get("file") or group.get("path")
        if not reference:
            raise DatabaseError(f"manifest groups[{index}] 缺少 file/path")
        group_path = Path(reference)
        if not group_path.is_absolute():
            group_path = path.parent / group_path
        group_payload, events = _load_event_file(group_path)
        group_payload = dict(group_payload)
        for key in ("seed", "lib_version"):
            if group_payload.get(key) is None and payload.get(key) is not None:
                group_payload[key] = payload[key]
        result.append((group_payload, events, group_path))
    return result


EVENT_CATEGORIES = {
    "PEST", "DISEASE", "GROWTH", "FOREIGN", "FIRE", "OBSTACLE", "SHORT_SUPPLY",
}
EVENT_TRUTH_LABELS = {"REAL", "DECOY"}
EVENT_DISPOSALS = {"CONFIRMED", "SUSPECTED", "UNKNOWN"}
EVENT_ACTIONS = {"SPRAY_UP", "STOP", "RECHECK", "NONE"}
EVENT_STATUSES = {"PENDING", "TRIGGERED", "DISPOSED", "ARCHIVED"}


def _validate_event_basics(event: dict, plot_id: str, index: int) -> None:
    event_id = event.get("event_id")
    if event_id is None or str(event_id).strip() == "":
        raise DatabaseError(f"第 {index} 条事件缺少必填 event_id")
    event_plot = event.get("plot_id")
    if event_plot is not None and event_plot != plot_id:
        raise DatabaseError(
            f"事件 {event_id} 的 plot_id={event_plot!r} 与目标 {plot_id!r} 不一致"
        )
    for field in ("category", "truth_label"):
        if event.get(field) is None:
            raise DatabaseError(f"事件 {event_id} 缺少必填 {field}")
    if event.get("category") not in EVENT_CATEGORIES:
        raise DatabaseError(f"事件 {event_id} 的 category 非法：{event.get('category')!r}")
    if event.get("truth_label") not in EVENT_TRUTH_LABELS:
        raise DatabaseError(f"事件 {event_id} 的 truth_label 非法：{event.get('truth_label')!r}")

    severity = event.get("severity")
    if severity is not None:
        valid_severity = (
            not isinstance(severity, bool)
            and isinstance(severity, (int, float))
            and math.isfinite(float(severity))
            and float(severity).is_integer()
            and 1 <= int(severity) <= 5
        )
        if not valid_severity:
            raise DatabaseError(f"事件 {event_id} 的 severity 必须是 1~5 的整数：{severity!r}")

    for field, allowed in (("disposal", EVENT_DISPOSALS), ("action", EVENT_ACTIONS)):
        value = event.get(field)
        if value is not None and value not in allowed:
            raise DatabaseError(f"事件 {event_id} 的 {field} 非法：{value!r}")
    status = event.get("status", "PENDING")
    if status is None:
        raise DatabaseError(f"事件 {event_id} 的 status 不能为 null")
    if status not in EVENT_STATUSES:
        raise DatabaseError(f"事件 {event_id} 的 status 非法：{status!r}")


def import_events(
    connection,
    source: str | Path | Sequence[dict],
    *,
    plot_id: str = "P01",
    strict: bool = False,
    seed: int | None = None,
    lib_version: str | None = None,
    source_group: str | None = None,
) -> dict:
    """导入事件并保留缺树跳过策略；调用方负责提交/回滚。"""
    if isinstance(source, (str, Path)):
        sources = read_event_sources(source)
    else:
        sources = [({"events": list(source)}, list(source), Path("<memory>"))]

    with connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM plot WHERE plot_id=%s", (plot_id,))
        if cursor.fetchone() is None:
            raise DatabaseError(f"目标 plot 不存在：{plot_id!r}")
        cursor.execute("SELECT tree_id, plot_id FROM tree WHERE plot_id=%s", (plot_id,))
        known_trees = {str(row["tree_id"]): str(row["plot_id"]) for row in cursor.fetchall()}

    rows_to_insert: list[list[Any]] = []
    missing_examples: list[str] = []
    total = 0
    missing_count = 0
    source_files: list[str] = []
    effective_seeds: list[Any] = []
    effective_versions: list[Any] = []

    for payload, events, source_path in sources:
        source_files.append(str(source_path))
        group_seed = payload.get("seed", seed)
        group_version = payload.get("lib_version", lib_version)
        if group_seed is not None and group_seed != "":
            effective_seeds.append(group_seed)
        if group_version is not None and group_version != "":
            effective_versions.append(group_version)
        for event_index, event in enumerate(events, start=1):
            total += 1
            if not isinstance(event, dict):
                raise DatabaseError(f"第 {event_index} 条事件必须是对象")
            _validate_event_basics(event, plot_id, event_index)
            normalized = dict(event)
            tree_id = normalized.get("tree_id")
            if tree_id is not None and str(tree_id) not in known_trees:
                missing_count += 1
                if len(missing_examples) < 10:
                    missing_examples.append(str(tree_id))
                continue
            if tree_id is not None and known_trees[str(tree_id)] != plot_id:
                raise DatabaseError(
                    f"事件 {normalized.get('event_id')} 的 tree_id={tree_id!r} "
                    f"属于其他 plot，不是 {plot_id!r}"
                )
            normalized["plot_id"] = plot_id
            if "status" not in normalized:
                normalized["status"] = "PENDING"
            normalized["seed"] = normalized.get("seed", group_seed)
            normalized["lib_version"] = normalized.get("lib_version", group_version)
            values = [normalized.get(key) for key in EVENT_FIELDS]
            values.append(normalized.get("source_group") or source_group or source_path.name)
            rows_to_insert.append(values)

    if strict and missing_count:
        raise MissingTreeError(missing_count, missing_examples)

    fields = (*EVENT_FIELDS, "source_group")
    sql = (
        f"INSERT INTO event ({','.join(fields)}) "
        f"VALUES ({','.join(['%s'] * len(fields))})"
    )
    if rows_to_insert:
        with connection.cursor() as cursor:
            cursor.executemany(sql, rows_to_insert)

    unique_seeds = list(dict.fromkeys(effective_seeds))
    unique_versions = list(dict.fromkeys(effective_versions))
    return {
        "events_seen": total,
        "events_inserted": len(rows_to_insert),
        "events_skipped_missing_tree": missing_count,
        "events_skipped": missing_count,
        "strict": bool(strict),
        "source_files": source_files,
        "seed": unique_seeds[0] if len(unique_seeds) == 1 else (unique_seeds or None),
        "seeds": unique_seeds,
        "seed_count": len(unique_seeds),
        "lib_version": unique_versions[0] if len(unique_versions) == 1
        else (unique_versions or None),
        "lib_versions": unique_versions,
        "requested_seed": seed,
        "requested_lib_version": lib_version,
    }


def verify_database(connection) -> dict:
    return verify_core_database(connection)
