#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MySQL 连接、配置和 Schema 初始化。

运行期只有这一个数据库入口。SQLite 仅允许出现在 ``migrate_mysql`` 与旧库
测试夹具中；本模块不提供任何 SQLite/JSON 回退。
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterator, Sequence

try:
    import pymysql
    from pymysql.err import MySQLError
except ImportError as exc:  # pragma: no cover - 依赖引导失败时的可读提示
    raise RuntimeError(
        "缺少 PyMySQL。请通过 run.py 启动，或安装 requirements-offline.txt 中 "
        "的 MySQL 依赖；不要复用其他 Python 版本的 .pydeps。"
    ) from exc

SOURCE_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = SOURCE_ROOT.parent
DEFAULT_SCHEMA_PATH = PROJECT_ROOT / "项目设计文档" / "芒飞有序_数据模型Schema.md"
CORE_TABLES = (
    "plot", "tree", "obstacle", "event", "node",
    "edge", "task", "assignment", "occupancy", "metric_result",
)
PLATFORM_TABLES = (
    "app_user", "user_session", "login_attempt", "audit_log",
    "device", "telemetry", "event_review", "mission_draft",
    "route_draft", "migration_item", "migration_run",
)
ALL_TABLES = CORE_TABLES + PLATFORM_TABLES
# (table, constraint_name)；与 Schema 5A 一一对应。
REQUIRED_FOREIGN_KEYS = {
    ("tree", "fk_tree_plot"), ("obstacle", "fk_obstacle_plot"),
    ("event", "fk_event_plot"), ("event", "fk_event_tree"),
    ("node", "fk_node_plot"), ("edge", "fk_edge_from"),
    ("edge", "fk_edge_to"), ("task", "fk_task_plot"),
    ("assignment", "fk_assignment_task"), ("occupancy", "fk_occupancy_edge"),
    ("user_session", "fk_session_user"), ("device", "fk_device_creator"),
    ("telemetry", "fk_telemetry_device"), ("event_review", "fk_review_user"),
    ("mission_draft", "fk_mission_user"), ("route_draft", "fk_route_user"),
}
# 业务唯一性不能只依赖自增 ID。
REQUIRED_PRIMARY_KEYS = {
    "plot": ["plot_id"], "tree": ["plot_id", "tree_id"],
    "obstacle": ["plot_id", "obstacle_id"], "event": ["plot_id", "event_id"],
    "node": ["node_id"], "edge": ["edge_id"], "task": ["task_id"],
    "assignment": ["schedule_id", "task_id"],
    "occupancy": ["schedule_id", "edge_id", "slice_index"],
    "metric_result": ["run_id", "metric_code"], "app_user": ["id"],
    "user_session": ["id"], "login_attempt": ["id"], "audit_log": ["id"],
    "device": ["id"], "telemetry": ["id"], "event_review": ["id"],
    "mission_draft": ["id"], "route_draft": ["id"],
    "migration_item": ["id"], "migration_run": ["id"],
}
REQUIRED_UNIQUE_KEYS = {
    "app_user": [{"username"}], "user_session": [{"token_hash"}],
    "device": [{"source", "source_key"}],
    "telemetry": [{"device_id", "source_key"}],
    "event_review": [{"review_key"}, {"source_key"}],
    "mission_draft": [{"source_key"}],
    "route_draft": [{"source_key"}],
    "migration_run": [{"source_kind", "source_sha256"}],
    "migration_item": [{"source_kind", "source_key"}],
}


class DatabaseError(RuntimeError):
    """数据库配置、Schema 或完整性校验失败。"""


@dataclass(frozen=True)
class MySQLConfig:
    host: str = "127.0.0.1"
    port: int = 3306
    database: str = "mango_orchard"
    user: str = "mango_app"
    password: str = ""
    connect_timeout: float = 5.0
    read_timeout: float = 30.0
    write_timeout: float = 30.0
    allow_empty_password: bool = False

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "MySQLConfig":
        env = os.environ if environ is None else environ

        def number(name: str, default: float) -> float:
            raw = env.get(name)
            if raw in (None, ""):
                return default
            try:
                value = float(raw)
                if value <= 0:
                    raise ValueError
                return value
            except ValueError as exc:
                raise DatabaseError(f"{name} 必须是正数") from exc

        port = int(number("MANGO_MYSQL_PORT", 3306))
        password = env.get("MANGO_MYSQL_PASSWORD", "")
        allow_empty = env.get("MANGO_MYSQL_ALLOW_EMPTY_PASSWORD", "") == "1"
        if not password and not allow_empty:
            raise DatabaseError(
                "缺少 MANGO_MYSQL_PASSWORD；请在本机环境变量中设置数据库密码。"
                "空密码仅用于显式开启的隔离测试实例。"
            )
        return cls(
            host=env.get("MANGO_MYSQL_HOST", "127.0.0.1"),
            port=port,
            database=env.get("MANGO_MYSQL_DB", "mango_orchard"),
            user=env.get("MANGO_MYSQL_USER", "mango_app"),
            password=password,
            connect_timeout=number("MANGO_MYSQL_CONNECT_TIMEOUT", 5.0),
            read_timeout=number("MANGO_MYSQL_READ_TIMEOUT", 30.0),
            write_timeout=number("MANGO_MYSQL_WRITE_TIMEOUT", 30.0),
            allow_empty_password=allow_empty,
        )

    def validated(self) -> "MySQLConfig":
        if not self.host or not self.user:
            raise DatabaseError("MySQL host/user 不能为空；管理连接的 database 可以为空")
        if not 1 <= int(self.port) <= 65535:
            raise DatabaseError("MySQL port 必须在 1~65535")
        if not self.password and not self.allow_empty_password:
            raise DatabaseError("MySQL 密码不能为空；测试空密码需显式允许")
        if self.database and not re.fullmatch(r"[A-Za-z0-9_$-]+", self.database):
            raise DatabaseError("数据库名只能包含字母、数字、下划线、$ 和 -")
        return self

    def without_database(self) -> "MySQLConfig":
        return replace(self, database="")

    def public_dict(self) -> dict[str, Any]:
        return {
            "host": self.host, "port": self.port, "database": self.database,
            "user": self.user, "password_configured": bool(self.password),
        }


def connect(config: MySQLConfig | None = None, *, database: str | None = None):
    """创建一个独立连接；调用方负责关闭或使用 ``connection`` 上下文。"""
    cfg = (config or MySQLConfig.from_env()).validated()
    try:
        return pymysql.connect(
            host=cfg.host,
            port=int(cfg.port),
            user=cfg.user,
            password=cfg.password,
            database=cfg.database if database is None else database,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
            connect_timeout=cfg.connect_timeout,
            read_timeout=cfg.read_timeout,
            write_timeout=cfg.write_timeout,
        )
    except MySQLError as exc:
        raise DatabaseError(
            f"无法连接 MySQL {cfg.host}:{cfg.port}/"
            f"{database if database is not None else cfg.database}（用户 {cfg.user}）：{exc}"
        ) from exc


@contextmanager
def connection(config: MySQLConfig | None = None) -> Iterator[Any]:
    conn = connect(config)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn) -> Iterator[Any]:
    """成功提交、异常回滚；不关闭调用方连接。"""
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def create_database(config: MySQLConfig) -> None:
    """用已提供的高权限连接创建数据库；不删除或重建已有库。"""
    cfg = config.validated()
    admin = replace(cfg, database="")
    conn = connect(admin)
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE IF NOT EXISTS `{cfg.database}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
            )
        conn.commit()
    finally:
        conn.close()


def extract_schema_sql(schema_path: str | Path | None = None) -> str:
    path = Path(schema_path) if schema_path is not None else DEFAULT_SCHEMA_PATH
    if not path.is_file():
        raise DatabaseError(f"数据模型 Schema 不存在：{path}")
    text = path.read_text(encoding="utf-8")
    blocks = re.findall(r"```sql\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    candidates = [
        block.strip() for block in blocks
        if re.search(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?plot`?\b",
                      block, flags=re.IGNORECASE)
    ]
    if not candidates:
        raise DatabaseError(f"Schema 中未找到包含 plot 的 SQL 代码块：{path}")
    matching = [
        block for block in candidates
        if "CREATE TABLE IF NOT EXISTS app_user" in block
    ]
    if not matching:
        raise DatabaseError(f"Schema 中未找到 MySQL 5A 运行建表块：{path}")
    sql = max(matching, key=lambda block: block.count("CREATE TABLE"))
    missing = [
        table for table in ALL_TABLES
        if not re.search(rf"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?{table}`?\b",
                         sql, flags=re.IGNORECASE)
    ]
    if missing:
        raise DatabaseError(f"Schema SQL 缺少表：{missing}")
    return sql + "\n"


def split_statements(sql: str) -> list[str]:
    """拆分本项目无存储过程/触发器的 DDL；忽略整行注释。"""
    statements: list[str] = []
    current: list[str] = []
    for line in sql.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--") or stripped.startswith("PRAGMA"):
            continue
        current.append(line)
        if stripped.endswith(";"):
            statement = "\n".join(current).strip().rstrip(";").strip()
            if statement:
                statements.append(statement)
            current = []
    tail = "\n".join(current).strip().rstrip(";").strip()
    if tail:
        statements.append(tail)
    return statements


def initialize_schema(conn, schema_path: str | Path | None = None) -> dict[str, int]:
    """幂等执行 CREATE TABLE IF NOT EXISTS 和索引；不删除任何数据。"""
    sql = extract_schema_sql(schema_path)
    statements = split_statements(sql)
    created_or_verified = 0
    try:
        with conn.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)
                created_or_verified += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"statements_executed": created_or_verified, "table_count": len(ALL_TABLES)}


def table_counts(conn, tables: Sequence[str] = ALL_TABLES) -> dict[str, int]:
    allowed = set(ALL_TABLES)
    unknown = set(tables) - allowed
    if unknown:
        raise DatabaseError(f"不允许查询未登记的表：{sorted(unknown)}")
    result: dict[str, int] = {}
    with conn.cursor() as cursor:
        for table in tables:
            cursor.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
            result[table] = int(cursor.fetchone()["n"])
    return result


def mysql_version(conn) -> str:
    with conn.cursor() as cursor:
        cursor.execute("SELECT VERSION() AS version")
        return str(cursor.fetchone()["version"])


def verify_core_database(conn) -> dict[str, Any]:
    """MySQL 版本的核心表计数与约束可读性检查。

    InnoDB 外键在写入时即时校验，因此不再模仿 SQLite 的全库
    ``foreign_key_check``；这里查询 ``information_schema`` 确认外键存在，
    并执行核心计数。表级 CHECK 由 MySQL 8.0.16+ 强制执行。
    """
    counts = table_counts(conn, CORE_TABLES)
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT TABLE_NAME AS table_name, CONSTRAINT_NAME AS constraint_name
            FROM information_schema.REFERENTIAL_CONSTRAINTS
            WHERE CONSTRAINT_SCHEMA = DATABASE()
            """
        )
        foreign_keys = cursor.fetchall()
        cursor.execute(
            """
            SELECT TABLE_NAME AS table_name, INDEX_NAME AS index_name,
                   GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) AS columns_list,
                   NON_UNIQUE AS non_unique
            FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
            GROUP BY TABLE_NAME, INDEX_NAME, NON_UNIQUE
            """
        )
        indexes = cursor.fetchall()
        cursor.execute(
            """
            SELECT TABLE_NAME AS table_name, ENGINE AS engine, TABLE_COLLATION AS collation_name
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN (%s)
            """ % ",".join(["%s"] * len(ALL_TABLES)),
            list(ALL_TABLES),
        )
        tables = cursor.fetchall()
    wrong_engine = [row["table_name"] for row in tables if row["engine"] != "InnoDB"]
    non_utf8mb4 = [
        row["table_name"] for row in tables
        if not str(row["collation_name"] or "").startswith("utf8mb4")
    ]
    actual_fks = {(row["table_name"], row["constraint_name"]) for row in foreign_keys}
    missing_foreign_keys = sorted(REQUIRED_FOREIGN_KEYS - actual_fks)
    actual_unique: dict[str, set[tuple[str, ...]]] = {}
    actual_primary: dict[str, set[tuple[str, ...]]] = {}
    for row in indexes:
        columns = tuple(str(row["columns_list"] or "").split(","))
        if row["index_name"] == "PRIMARY":
            actual_primary.setdefault(row["table_name"], set()).add(columns)
        elif int(row["non_unique"]) == 0:
            # 普通 UNIQUE 不能替代真正的 PRIMARY；否则删主键可能假通过。
            actual_unique.setdefault(row["table_name"], set()).add(columns)
    missing_primary_keys = []
    for table, expected_columns in REQUIRED_PRIMARY_KEYS.items():
        primary = next((columns for columns in actual_primary.get(table, set())
                        if tuple(sorted(columns)) == tuple(sorted(expected_columns))), None)
        if primary is None:
            missing_primary_keys.append({"table": table, "columns": expected_columns})
    missing_unique_keys = []
    for table, column_sets in REQUIRED_UNIQUE_KEYS.items():
        actual = {tuple(sorted(item)) for item in actual_unique.get(table, set())}
        for columns in column_sets:
            if tuple(sorted(columns)) not in actual:
                missing_unique_keys.append({"table": table, "columns": sorted(columns)})
    ok = (not wrong_engine and not non_utf8mb4 and len(tables) == len(ALL_TABLES)
          and not missing_foreign_keys and not missing_primary_keys
          and not missing_unique_keys)
    return {
        "ok": ok,
        "engine": "InnoDB",
        "foreign_keys": foreign_keys,
        "foreign_key_count": len(foreign_keys),
        "required_foreign_key_count": len(REQUIRED_FOREIGN_KEYS),
        "required_primary_key_count": len(REQUIRED_PRIMARY_KEYS),
        "required_unique_key_count": sum(
            len(columns) for columns in REQUIRED_UNIQUE_KEYS.values()),
        "missing_foreign_keys": [
            {"table": table, "constraint": name} for table, name in missing_foreign_keys
        ],
        "missing_primary_keys": missing_primary_keys,
        "missing_unique_keys": missing_unique_keys,
        "wrong_engine": wrong_engine,
        "non_utf8mb4": non_utf8mb4,
        "counts": counts,
        "integrity_check": ["ok"] if ok else ["failed"],
        "foreign_key_violations": [],
        "tree_count": counts["tree"],
        "event_count": counts["event"],
        "plot_count": counts["plot"],
    }
