#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据库管理命令：初始化、创建管理员、检查连接与计数。"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import sys
from typing import Sequence

from .auth import hash_password, normalize_username, validate_password
from .db import (
    MySQLConfig,
    create_database,
    initialize_schema,
    mysql_version,
    table_counts,
    verify_core_database,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="芒飞有序 MySQL 管理")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-db", help="创建数据库（可选）和缺失的数据表")
    init.add_argument("--create-database", action="store_true",
                      help="使用当前管理员连接执行 CREATE DATABASE IF NOT EXISTS")
    init.add_argument("--schema", type=str, default=None)
    check = sub.add_parser("check-db", help="检查连接、版本、引擎和核心表")
    admin = sub.add_parser("create-admin", help="创建或显式重置管理员（需要 app_user 写权限）")
    admin.add_argument("--username", default="admin")
    admin.add_argument("--display-name", default="项目管理员")
    admin.add_argument("--password-env", default="MANGO_ADMIN_PASSWORD",
                       help="读取密码的环境变量；未设置时交互式输入")
    admin.add_argument("--reset-password", action="store_true",
                       help="同名用户存在时重置密码并恢复为启用的 ADMIN")
    return parser


def _config_from_args(args) -> MySQLConfig:
    # 管理命令与服务共用环境变量；空密码仅限显式开启的隔离测试。
    return MySQLConfig.from_env()


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = _config_from_args(args)
        if args.command == "init-db" and args.create_database:
            create_database(config)
        from .db import connect
        conn = connect(config)
        try:
            if args.command == "init-db":
                result = initialize_schema(conn, args.schema)
                print(json.dumps({"ok": True, "database": config.public_dict(), **result},
                                 ensure_ascii=False, indent=2))
            elif args.command == "check-db":
                result = verify_core_database(conn)
                result["version"] = mysql_version(conn)
                result["database"] = config.database
                print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
                return 0 if result["ok"] else 1
            elif args.command == "create-admin":
                username = normalize_username(args.username)
                password = os.environ.get(args.password_env, "")
                if not password:
                    if not sys.stdin.isatty():
                        raise ValueError(
                            f"未设置 {args.password_env}，且当前不是可交互终端；"
                            "请通过环境变量提供一次性强密码"
                        )
                    password = getpass.getpass("管理员密码（至少 10 位）：")
                    confirmation = getpass.getpass("再次输入密码：")
                    if password != confirmation:
                        raise ValueError("两次输入的密码不一致")
                validate_password(password)
                now = __import__("datetime").datetime.now(
                    __import__("datetime").timezone.utc
                ).isoformat(timespec="seconds")
                password_hash = hash_password(password)
                with conn.cursor() as cursor:
                    cursor.execute("SELECT id, role, is_active FROM app_user WHERE username=%s",
                                   (username,))
                    existing = cursor.fetchone()
                    if existing and not args.reset_password:
                        print(json.dumps({
                            "ok": False, "reason": "USER_EXISTS", "username": username,
                            "hint": "如确需重置，请显式加 --reset-password",
                        }, ensure_ascii=False, indent=2))
                        return 2
                    if existing:
                        cursor.execute(
                            "UPDATE app_user SET password_hash=%s, role='ADMIN', "
                            "is_active=1, display_name=%s, updated_at=%s, "
                            "password_changed_at=%s WHERE id=%s",
                            (password_hash, args.display_name, now, now, existing["id"]),
                        )
                        user_id = existing["id"]
                        action = "ADMIN_PASSWORD_RESET"
                    else:
                        cursor.execute(
                            "INSERT INTO app_user "
                            "(username,display_name,role,password_hash,is_active,"
                            "created_at,updated_at,password_changed_at) "
                            "VALUES (%s,%s,'ADMIN',%s,1,%s,%s,%s)",
                            (username, args.display_name, password_hash, now, now, now),
                        )
                        user_id = cursor.lastrowid
                        action = "ADMIN_CREATED"
                    cursor.execute(
                        "INSERT INTO audit_log "
                        "(at,user_id,username,action,object_type,object_id,result,ip,detail) "
                        "VALUES (%s,NULL,%s,%s,'USER',%s,'SUCCESS',NULL,%s)",
                        (now, username, action, str(user_id),
                         json.dumps({"bootstrap": True}, ensure_ascii=False)),
                    )
                conn.commit()
                print(json.dumps({"ok": True, "action": action, "user_id": user_id,
                                  "username": username, "role": "ADMIN"},
                                 ensure_ascii=False, indent=2))
        finally:
            conn.close()
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2),
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
