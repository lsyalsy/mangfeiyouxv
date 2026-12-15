#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""初始化/导入/校验 MySQL 果园核心数据的命令行入口。

用法（cwd=源码，先配置 MANGO_MYSQL_*）::

    python run.py scene.init_db --verify-only
    python run.py scene.init_db --trees-csv out/trees.csv \
        --events events/out/manifest_v1.json --plot-id P01

旧 ``--db out/orchard.db`` 参数仅用于给出迁移提示，不再创建 SQLite。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .db import (
    DatabaseError,
    import_events,
    import_trees,
    initialize_database,
    replace_plot_content,
    upsert_plot,
    verify_database,
)
from .orchard_layout import DEFAULT_UPDATED_AT
from webplatform.db import transaction


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="初始化 MySQL 表并导入 plot/tree/event；不会删除整个中心库",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--db", type=Path, default=None,
                        help="已废弃：旧 SQLite 路径；请改用 webplatform.migrate_mysql")
    parser.add_argument("--schema", type=Path, default=None, help="可选 Schema.md 路径")
    parser.add_argument("--overwrite", action="store_true",
                        help="已废弃：中心库不允许 overwrite；请用 --replace-plot-data")
    parser.add_argument("--replace-plot-data", action="store_true",
                        help="显式重建同一 plot_id 的树/障碍/事件，不影响其他地块")
    parser.add_argument("--init-schema", action="store_true",
                        help="允许当前连接执行幂等 DDL；默认只校验已初始化 Schema")
    parser.add_argument("--verify-only", action="store_true", help="只校验中心库")
    parser.add_argument("--trees-csv", type=Path, help="可选 trees.csv")
    parser.add_argument("--events", type=Path, help="事件 JSON 或 manifest_v1.json")
    parser.add_argument("--plot-id", default="P01")
    parser.add_argument("--plot-name", default="果园测试地块")
    parser.add_argument("--area-mu", type=float, default=100.0)
    parser.add_argument("--dem-source", default="SYNTHETIC_TEST")
    parser.add_argument("--row-spacing-m", type=float, default=3.0)
    parser.add_argument("--tree-spacing-m", type=float, default=4.0)
    parser.add_argument("--seed", type=int, default=None, help="覆盖缺失的事件 seed")
    parser.add_argument("--lib-version", default=None, help="覆盖缺失的事件库版本")
    parser.add_argument("--strict-events", action="store_true", help="缺失 tree_id 时报错")
    parser.add_argument("--updated-at", default=DEFAULT_UPDATED_AT)
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.db is not None:
        print("--db 已废弃：运行库为 MySQL；旧文件请通过 "
              "webplatform.migrate_mysql --sqlite 只读迁移。", file=sys.stderr)
        return 2
    if args.overwrite:
        print("--overwrite 已废弃：禁止删除中心库；如需重建指定地块，"
              "请显式使用 --replace-plot-data。", file=sys.stderr)
        return 2
    connection = None
    try:
        if args.verify_only:
            from webplatform.db import connect
            connection = connect()
            report = verify_database(connection)
        else:
            connection = initialize_database(schema_path=args.schema,
                                              create_schema=args.init_schema)
            with transaction(connection):
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1 FROM plot WHERE plot_id=%s", (args.plot_id,))
                    exists = cursor.fetchone() is not None
                if exists and not args.replace_plot_data:
                    raise DatabaseError(
                        f"plot_id={args.plot_id} 已存在；如只重建该地块，"
                        "请显式加 --replace-plot-data")
                upsert_plot(connection, {
                    "plot_id": args.plot_id,
                    "name": args.plot_name,
                    "area_mu": args.area_mu,
                    "dem_source": args.dem_source,
                    "row_spacing_m": args.row_spacing_m,
                    "tree_spacing_m": args.tree_spacing_m,
                    "tree_count": 0,
                    "block_size": 8,
                    "updated_at": args.updated_at,
                })
                if exists:
                    replace_plot_content(connection, args.plot_id)
                count = 0
                if args.trees_csv:
                    count = import_trees(
                        connection, args.trees_csv,
                        plot_id=args.plot_id, updated_at=args.updated_at,
                    )
                    with connection.cursor() as cursor:
                        cursor.execute("UPDATE plot SET tree_count=%s WHERE plot_id=%s",
                                       (count, args.plot_id))
                if args.events:
                    summary = import_events(
                        connection, args.events, plot_id=args.plot_id,
                        strict=args.strict_events, seed=args.seed,
                        lib_version=args.lib_version,
                    )
                    print(json.dumps(summary, ensure_ascii=False, indent=2))
            report = verify_database(connection)
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        return 0 if report.get("ok", True) else 1
    except (DatabaseError, OSError, ValueError) as exc:
        print(f"MySQL 初始化/校验失败：{exc}", file=sys.stderr)
        return 2
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
