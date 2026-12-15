#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用户密码、数据库会话、CSRF、登录限流与审计。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import transaction

ROLES = {"VIEWER", "EDITOR", "ADMIN"}
WRITE_ROLES = {"EDITOR", "ADMIN"}
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
PASSWORD_HASH_RE = re.compile(r"^scrypt\$(\d+)\$(\d+)\$(\d+)\$([A-Za-z0-9+/=]+)\$([A-Za-z0-9+/=]+)$")
DUMMY_PASSWORD_HASH = None


class AuthError(ValueError):
    """认证或输入错误，由 HTTP 层映射状态码。"""

    status = 400


class Unauthorized(AuthError):
    status = 401


class Forbidden(AuthError):
    status = 403


class Conflict(AuthError):
    status = 409


class RateLimited(AuthError):
    status = 429


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat(timespec="seconds")


def parse_time(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        result = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            result = datetime.fromisoformat(text)
        except ValueError:
            return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def normalize_username(username: Any) -> str:
    text = str(username or "").strip()
    if not USERNAME_RE.fullmatch(text):
        raise AuthError("用户名需为 3~64 位字母、数字、点、下划线或短横线")
    return text


def validate_password(password: Any) -> str:
    if not isinstance(password, str) or not 10 <= len(password) <= 200:
        raise AuthError("密码长度需为 10~200 位")
    if password.strip().lower() in {"admin12345", "1234567890", "password123"}:
        raise AuthError("请使用非弱密码")
    return password


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def hash_password(password: str) -> str:
    validate_password(password)
    salt = secrets.token_bytes(16)
    n, r, p = 2**14, 8, 1
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                           dklen=32, maxmem=64 * 1024 * 1024)
    return f"scrypt${n}${r}${p}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        match = PASSWORD_HASH_RE.fullmatch(encoded or "")
        if not match:
            return False
        n, r, p = int(match.group(1)), int(match.group(2)), int(match.group(3))
        if not (2**12 <= n <= 2**17 and 1 <= r <= 16 and 1 <= p <= 4):
            return False
        salt = _unb64(match.group(4))
        expected = _unb64(match.group(5))
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                               dklen=len(expected), maxmem=128 * 1024 * 1024)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, ValueError, MemoryError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def public_user(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "is_active": bool(row.get("is_active", 1)),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "last_login_at": row.get("last_login_at"),
    }


@contextmanager
def _login_rate_lock(conn):
    """用 MySQL 命名锁串行化同一账号/IP 的失败计数检查。

    GET_LOCK 是连接级咨询锁，事务提交/回滚不会自动释放，必须在 finally
    中显式 RELEASE_LOCK，避免并发登录时各自看到旧计数而绕过阈值。
    """
    name = "mango_login_rate"
    with conn.cursor() as cursor:
        cursor.execute("SELECT GET_LOCK(%s, 5) AS acquired", (name,))
        acquired = int(cursor.fetchone()["acquired"] or 0) == 1
    if not acquired:
        raise RateLimited("登录校验繁忙，请稍后重试")
    try:
        yield
    finally:
        try:
            with conn.cursor() as cursor:
                cursor.execute("SELECT RELEASE_LOCK(%s)", (name,))
            conn.commit()
        except Exception as release_exc:
            # 保留 401/429 等原始异常；连接关闭时 MySQL 也会释放命名锁。
            print(f"WARNING: failed to release login rate lock: {release_exc}")


def login_attempt_allowed(conn, username: str, ip: str) -> None:
    """调用方必须处于 ``login_rate_limited_attempt`` 临界区。"""
    since = time.time() - 15 * 60
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) AS n FROM login_attempt "
            "WHERE username=%s AND ip=%s AND success=0 AND attempted_at_epoch>%s",
            (username, ip, since),
        )
        same = int(cursor.fetchone()["n"])
        cursor.execute(
            "SELECT COUNT(*) AS n FROM login_attempt "
            "WHERE ip=%s AND success=0 AND attempted_at_epoch>%s",
            (ip, since),
        )
        global_count = int(cursor.fetchone()["n"])
    if same >= 8 or global_count >= 30:
        raise RateLimited("登录失败次数过多，请 15 分钟后再试或联系管理员")


def record_login_attempt(conn, username: str, ip: str, success: bool) -> None:
    """在登录临界区内记录并提交；调用方不得提前释放命名锁。"""
    with conn.cursor() as cursor:
        cursor.execute(
            "INSERT INTO login_attempt (username,ip,attempted_at_epoch,success) "
            "VALUES (%s,%s,%s,%s)",
            (username[:64], ip[:64], time.time(), 1 if success else 0),
        )
    conn.commit()


@contextmanager
def login_rate_limited_attempt(conn, username: str, ip: str):
    """检查、密码校验和结果写入共享同一临界区，避免并发计数窗口。"""
    with _login_rate_lock(conn):
        login_attempt_allowed(conn, username, ip)
        yield


def create_session(conn, user: dict, ip: str | None, user_agent: str | None,
                   lifetime_hours: float = 12.0) -> tuple[str, str, str]:
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    now = utc_now()
    expires = now + timedelta(hours=lifetime_hours)
    with transaction(conn):
        with conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO user_session "
                "(user_id,token_hash,csrf_token,created_at,expires_at,last_seen_at,ip,user_agent) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (user["id"], token_hash(raw_token), csrf_token,
                 now.isoformat(timespec="seconds"), expires.isoformat(timespec="seconds"),
                 now.isoformat(timespec="seconds"), (ip or "")[:64],
                 (user_agent or "")[:255]),
            )
            cursor.execute("UPDATE app_user SET last_login_at=%s WHERE id=%s",
                           (now.isoformat(timespec="seconds"), user["id"]))
    return raw_token, csrf_token, expires.isoformat(timespec="seconds")


def resolve_session(conn, raw_token: str | None) -> tuple[dict, dict] | None:
    if not raw_token:
        return None
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT u.id,u.username,u.display_name,u.role,u.is_active,
                   u.created_at,u.updated_at,u.last_login_at,
                   s.id AS session_id,s.csrf_token,s.expires_at,s.revoked_at,
                   s.last_seen_at
            FROM user_session s JOIN app_user u ON u.id=s.user_id
            WHERE s.token_hash=%s
            """,
            (token_hash(raw_token),),
        )
        row = cursor.fetchone()
    if not row or row.get("revoked_at") or not row.get("is_active"):
        return None
    expires = parse_time(row.get("expires_at"))
    if expires is None or expires <= utc_now():
        return None
    session = {
        "id": row["session_id"],
        "csrf_token": row["csrf_token"],
        "expires_at": row["expires_at"],
        "last_seen_at": row.get("last_seen_at"),
    }
    user = public_user(row)
    return user, session


def require_user(conn, raw_token: str | None) -> tuple[dict, dict]:
    resolved = resolve_session(conn, raw_token)
    if resolved is None:
        raise Unauthorized("请先登录，或登录会话已过期")
    return resolved


def require_role(user: dict, allowed: set[str]) -> None:
    if user.get("role") not in allowed:
        raise Forbidden("当前角色没有执行此操作的权限")


def revoke_sessions(conn, user_id: int, *, except_session_id: int | None = None) -> None:
    sql = "UPDATE user_session SET revoked_at=%s WHERE user_id=%s AND revoked_at IS NULL"
    args: list[Any] = [iso_now(), user_id]
    if except_session_id is not None:
        sql += " AND id<>%s"
        args.append(except_session_id)
    with conn.cursor() as cursor:
        cursor.execute(sql, args)


_REDACT_KEYS = {"password", "new_password", "current_password", "token",
                "csrf_token", "device_token", "authorization", "secret"}


def sanitize_detail(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): ("[REDACTED]" if str(key).lower() in _REDACT_KEYS
                       else sanitize_detail(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_detail(item) for item in value]
    if isinstance(value, str) and len(value) > 1000:
        return value[:1000] + "…"
    return value


def audit(conn, *, user: dict | None, action: str, result: str,
          ip: str | None = None, object_type: str | None = None,
          object_id: str | int | None = None, detail: Any = None,
          commit: bool = False) -> None:
    with conn.cursor() as cursor:
        cursor.execute(
            "INSERT INTO audit_log "
            "(at,user_id,username,action,object_type,object_id,result,ip,detail) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (iso_now(), user["id"] if user else None,
             user.get("username") if user else None,
             action[:64], (object_type or None),
             str(object_id)[:128] if object_id is not None else None,
             result[:16], (ip or "")[:64] or None,
             json.dumps(sanitize_detail(detail), ensure_ascii=False, default=str)
             if detail is not None else None),
        )
    if commit:
        conn.commit()


def list_users(conn) -> list[dict]:
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id,username,display_name,role,is_active,created_at,updated_at,"
            "last_login_at FROM app_user ORDER BY id"
        )
        return [public_user(row) for row in cursor.fetchall()]


def create_user(conn, *, actor: dict, username: str, password: str,
                display_name: str, role: str) -> dict:
    username = normalize_username(username)
    password = validate_password(password)
    role = str(role or "").upper()
    if role not in ROLES:
        raise AuthError("role 必须是 VIEWER、EDITOR 或 ADMIN")
    display_name = str(display_name or "").strip()
    if not display_name or len(display_name) > 80:
        raise AuthError("显示名称需为 1~80 个字符")
    now = iso_now()
    try:
        with transaction(conn):
            with conn.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO app_user "
                    "(username,display_name,role,password_hash,is_active,"
                    "created_at,updated_at,password_changed_at) "
                    "VALUES (%s,%s,%s,%s,1,%s,%s,%s)",
                    (username, display_name, role, hash_password(password),
                     now, now, now),
                )
                user_id = cursor.lastrowid
            audit(conn, user=actor, action="USER_CREATE", object_type="USER",
                  object_id=user_id, result="SUCCESS",
                  detail={"username": username, "role": role})
            with conn.cursor() as cursor:
                cursor.execute("SELECT * FROM app_user WHERE id=%s", (user_id,))
                row = cursor.fetchone()
        return public_user(row)
    except Exception as exc:
        if exc.__class__.__name__ == "IntegrityError":
            raise Conflict("用户名已存在") from exc
        raise


def _lock_active_admins(conn) -> list[dict]:
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id,username FROM app_user "
            "WHERE role='ADMIN' AND is_active=1 FOR UPDATE"
        )
        return list(cursor.fetchall())


def update_user(conn, *, actor: dict, user_id: int, changes: dict,
                ip: str | None = None) -> dict:
    allowed = {"display_name", "role", "is_active"}
    unknown = set(changes) - allowed
    if unknown:
        raise AuthError(f"不允许修改字段：{sorted(unknown)}")
    with transaction(conn):
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM app_user WHERE id=%s FOR UPDATE", (user_id,))
            target = cursor.fetchone()
        if target is None:
            raise Unauthorized("用户不存在")
        next_role = str(changes.get("role", target["role"])).upper()
        raw_active = changes.get("is_active", target["is_active"])
        if isinstance(raw_active, bool):
            next_active = raw_active
        elif isinstance(raw_active, int) and raw_active in (0, 1):
            next_active = bool(raw_active)
        else:
            raise AuthError("is_active 必须是 JSON 布尔值 true/false")
        if next_role not in ROLES:
            raise AuthError("角色非法")
        if target["role"] == "ADMIN" and target["is_active"] and (
                next_role != "ADMIN" or not next_active):
            admins = _lock_active_admins(conn)
            if len(admins) <= 1:
                raise Conflict("不能停用或降级最后一个有效管理员")
        display_name = str(changes.get("display_name", target["display_name"])).strip()
        if not display_name or len(display_name) > 80:
            raise AuthError("显示名称需为 1~80 个字符")
        with conn.cursor() as cursor:
            cursor.execute(
                "UPDATE app_user SET display_name=%s,role=%s,is_active=%s,updated_at=%s "
                "WHERE id=%s",
                (display_name, next_role, 1 if next_active else 0, iso_now(), user_id),
            )
        if not next_active:
            revoke_sessions(conn, user_id)
        audit(conn, user=actor, action="USER_UPDATE", object_type="USER",
              object_id=user_id, result="SUCCESS", ip=ip,
              detail={"role": next_role, "is_active": next_active})
        with conn.cursor() as cursor:
            cursor.execute("SELECT * FROM app_user WHERE id=%s", (user_id,))
            row = cursor.fetchone()
    return public_user(row)


def reset_password(conn, *, actor: dict, user_id: int, new_password: str,
                   ip: str | None = None) -> None:
    new_password = validate_password(new_password)
    with transaction(conn):
        with conn.cursor() as cursor:
            cursor.execute("SELECT id,username FROM app_user WHERE id=%s FOR UPDATE",
                           (user_id,))
            target = cursor.fetchone()
        if target is None:
            raise Unauthorized("用户不存在")
        now = iso_now()
        with conn.cursor() as cursor:
            cursor.execute(
                "UPDATE app_user SET password_hash=%s,password_changed_at=%s,updated_at=%s "
                "WHERE id=%s",
                (hash_password(new_password), now, now, user_id),
            )
        revoke_sessions(conn, user_id)
        audit(conn, user=actor, action="USER_PASSWORD_RESET", object_type="USER",
              object_id=user_id, result="SUCCESS", ip=ip,
              detail={"username": target["username"]})


def change_own_password(conn, *, user: dict, session_id: int,
                        current_password: str, new_password: str,
                        ip: str | None = None) -> None:
    new_password = validate_password(new_password)
    with transaction(conn):
        with conn.cursor() as cursor:
            cursor.execute("SELECT password_hash FROM app_user WHERE id=%s FOR UPDATE",
                           (user["id"],))
            row = cursor.fetchone()
        if row is None or not verify_password(current_password, row["password_hash"]):
            raise Forbidden("当前密码不正确")
        now = iso_now()
        with conn.cursor() as cursor:
            cursor.execute(
                "UPDATE app_user SET password_hash=%s,password_changed_at=%s,updated_at=%s "
                "WHERE id=%s",
                (hash_password(new_password), now, now, user["id"]),
            )
        revoke_sessions(conn, user["id"], except_session_id=session_id)
        audit(conn, user=user, action="AUTH_PASSWORD_CHANGE", object_type="USER",
              object_id=user["id"], result="SUCCESS", ip=ip)


def list_audit(conn, limit: int = 100) -> list[dict]:
    limit = max(1, min(int(limit), 500))
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id,at,user_id,username,action,object_type,object_id,result,ip,detail "
            "FROM audit_log ORDER BY id DESC LIMIT %s", (limit,)
        )
        rows = cursor.fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["detail"] = json.loads(item["detail"]) if item.get("detail") else None
        except (TypeError, ValueError):
            pass
        result.append(item)
    return result
