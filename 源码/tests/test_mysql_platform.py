#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实 MySQL 集成测试。

默认跳过；显式设置 MANGO_TEST_MYSQL=1 与隔离实例连接信息后运行。
每个测试类使用 mango_test_<uuid> 数据库，只允许删除此前缀的库。
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

from webplatform.db import MySQLConfig, connect, create_database, initialize_schema

MYSQL_ENABLED = os.environ.get("MANGO_TEST_MYSQL") == "1"
MYSQL_HOST = os.environ.get("MANGO_TEST_MYSQL_HOST", "127.0.0.1")
MYSQL_PORT = int(os.environ.get("MANGO_TEST_MYSQL_PORT", "3307"))
MYSQL_USER = os.environ.get("MANGO_TEST_MYSQL_USER", "root")
MYSQL_PASSWORD = os.environ.get("MANGO_TEST_MYSQL_PASSWORD", "")


def test_config(database: str) -> MySQLConfig:
    return MySQLConfig(
        host=MYSQL_HOST, port=MYSQL_PORT, database=database, user=MYSQL_USER,
        password=MYSQL_PASSWORD, allow_empty_password=not MYSQL_PASSWORD,
        connect_timeout=5,
    )


@unittest.skipUnless(MYSQL_ENABLED, "需要显式 MANGO_TEST_MYSQL=1 和隔离 MySQL")
class MySQLTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = f"mango_test_{uuid.uuid4().hex[:16]}"
        if not cls.database.startswith("mango_test_"):
            raise RuntimeError("测试库必须使用 mango_test_ 前缀")
        cls.config = test_config(cls.database)
        create_database(cls.config)
        cls.conn = connect(cls.config)
        initialize_schema(cls.conn)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.conn.close()
        finally:
            admin = connect(test_config(""))
            try:
                with admin.cursor() as cursor:
                    if cls.database.startswith("mango_test_"):
                        cursor.execute(f"DROP DATABASE IF EXISTS `{cls.database}`")
                admin.commit()
            finally:
                admin.close()

    def reconnect(self):
        return connect(self.config)


class AuthAndRepositoryTests(MySQLTestCase):
    def setUp(self):
        from webplatform import auth
        self.auth = auth
        self.admin = auth.create_user(
            self.conn, actor={"id": None, "username": "system"},
            username=f"admin_{uuid.uuid4().hex[:6]}", password="Admin-pass-2026",
            display_name="管理员", role="ADMIN",
        ) if False else None
        # 首个管理员直接写入，避免引导审计引用不存在的用户。
        now = auth.iso_now()
        with self.conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO app_user (username,display_name,role,password_hash,is_active,"
                "created_at,updated_at) VALUES (%s,%s,'ADMIN',%s,1,%s,%s)",
                (f"admin_{uuid.uuid4().hex[:8]}", "管理员",
                 auth.hash_password("Admin-pass-2026"), now, now),
            )
            admin_id = cursor.lastrowid
        self.conn.commit()
        self.admin = {"id": admin_id, "username": cursor and None}
        with self.conn.cursor() as cursor:
            cursor.execute("SELECT * FROM app_user WHERE id=%s", (admin_id,))
            self.admin = auth.public_user(cursor.fetchone())

    def test_password_session_csrf_and_last_admin(self):
        auth = self.auth
        self.assertTrue(auth.verify_password("Admin-pass-2026",
                                              auth.hash_password("Another-pass-2026")) is False)
        raw, csrf, _ = auth.create_session(self.conn, self.admin, "127.0.0.1", "test")
        user, session = auth.require_user(self.conn, raw)
        self.assertEqual(user["role"], "ADMIN")
        self.assertEqual(session["csrf_token"], csrf)
        auth.require_role(user, auth.WRITE_ROLES)
        with self.conn.cursor() as cursor:
            cursor.execute(
                "UPDATE app_user SET role='VIEWER' WHERE role='ADMIN' AND id<>%s",
                (self.admin["id"],))
        self.conn.commit()
        with self.assertRaises(auth.Conflict):
            auth.update_user(self.conn, actor=self.admin, user_id=self.admin["id"],
                             changes={"role": "VIEWER"})
        viewer = auth.create_user(
            self.conn, actor=self.admin, username="viewer1", password="Viewer-pass-2026",
            display_name="查看者", role="VIEWER")
        raw_viewer, _, _ = auth.create_session(self.conn, viewer, "127.0.0.1", "test")
        resolved, _ = auth.require_user(self.conn, raw_viewer)
        auth.require_role(resolved, {"VIEWER"})
        with self.assertRaises(auth.Forbidden):
            auth.require_role(resolved, auth.WRITE_ROLES)
        auth.update_user(self.conn, actor=self.admin, user_id=viewer["id"],
                         changes={"is_active": False})
        self.conn.commit()
        with self.assertRaises(auth.Unauthorized):
            auth.require_user(self.conn, raw_viewer)
        editor = auth.create_user(
            self.conn, actor=self.admin, username="editor_reset",
            password="Editor-pass-2026", display_name="待重置编辑", role="EDITOR")
        raw_editor, _, _ = auth.create_session(self.conn, editor, "127.0.0.1", "test")
        auth.reset_password(self.conn, actor=self.admin, user_id=editor["id"],
                            new_password="Changed-pass-2026")
        self.conn.commit()
        with self.assertRaises(auth.Unauthorized):
            auth.require_user(self.conn, raw_editor)
        with self.assertRaises(auth.AuthError):
            auth.update_user(self.conn, actor=self.admin, user_id=viewer["id"],
                             changes={"is_active": "false"})

    def test_schema_required_constraints_detected(self):
        from webplatform.db import verify_core_database
        report = verify_core_database(self.conn)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["missing_foreign_keys"], [])
        self.assertEqual(report["missing_primary_keys"], [])
        self.assertEqual(report["missing_unique_keys"], [])
        self.assertEqual(report["foreign_key_count"], 16)
        self.assertEqual(report["required_primary_key_count"], 21)
        self.assertEqual(report["required_unique_key_count"], 10)

        # DDL 会隐式提交；无论断言是否失败都恢复原约束，避免影响同类后续测试。
        try:
            with self.conn.cursor() as cursor:
                cursor.execute("ALTER TABLE event DROP PRIMARY KEY")
            dropped_pk = verify_core_database(self.conn)
            self.assertFalse(dropped_pk["ok"])
            self.assertIn({"table": "event", "columns": ["plot_id", "event_id"]},
                          dropped_pk["missing_primary_keys"])
        finally:
            with self.conn.cursor() as cursor:
                cursor.execute("ALTER TABLE event ADD PRIMARY KEY (plot_id, event_id)")
            self.conn.commit()

        # 同列普通 UNIQUE 不是 PRIMARY，不能掩盖主键被删除（R4 F1）。
        try:
            with self.conn.cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE event ADD UNIQUE KEY uq_event_pk_substitute "
                    "(plot_id, event_id)")
                cursor.execute("ALTER TABLE event DROP PRIMARY KEY")
            substitute_only = verify_core_database(self.conn)
            self.assertFalse(substitute_only["ok"])
            self.assertIn({"table": "event", "columns": ["plot_id", "event_id"]},
                          substitute_only["missing_primary_keys"])
        finally:
            with self.conn.cursor() as cursor:
                cursor.execute("ALTER TABLE event ADD PRIMARY KEY (plot_id, event_id)")
                cursor.execute("ALTER TABLE event DROP INDEX uq_event_pk_substitute")
            self.conn.commit()

        try:
            with self.conn.cursor() as cursor:
                cursor.execute("ALTER TABLE event_review DROP INDEX uq_review_source")
            dropped_uk = verify_core_database(self.conn)
            self.assertFalse(dropped_uk["ok"])
            self.assertIn({"table": "event_review", "columns": ["source_key"]},
                          dropped_uk["missing_unique_keys"])
        finally:
            with self.conn.cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE event_review ADD UNIQUE KEY uq_review_source (source_key)")
            self.conn.commit()
        restored = verify_core_database(self.conn)
        self.assertTrue(restored["ok"], restored)

    def test_device_concurrent_telemetry_and_persistence(self):
        from webplatform import repository
        device, token = repository.create_device(
            self.conn, body={"name": "并发传感器", "type": "sensor", "protocol": "HTTP"},
            user=self.admin)
        self.conn.commit()

        def report(index):
            conn = self.reconnect()
            try:
                result, inserted = repository.ingest_telemetry(
                    conn, device_id=device["id"], payload={"temperature": 20 + index},
                    remote="127.0.0.1", token=token)
                conn.commit()
                return inserted
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(report, range(24)))
        self.assertEqual(sum(results), 24)
        duplicate, inserted = repository.ingest_telemetry(
            self.conn, device_id=device["id"], payload={"temperature": 20},
            remote="127.0.0.1", token=token, source_key="replay-001")
        self.conn.commit()
        self.assertTrue(inserted)
        _, inserted = repository.ingest_telemetry(
            self.conn, device_id=device["id"], payload={"temperature": 20},
            remote="127.0.0.1", token=token, source_key="replay-001")
        self.conn.commit()
        self.assertFalse(inserted)
        conn = self.reconnect()
        try:
            row = repository.get_device_row(conn, device["id"])
            self.assertEqual(int(row["telemetry_count"]), 25)
            with conn.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) AS n FROM telemetry WHERE device_id=%s",
                               (device["id"],))
                self.assertEqual(cursor.fetchone()["n"], 25)
            items = repository.list_telemetry(conn, device["id"], 100)
            self.assertEqual(len(items), 25)
            latest = json.loads(row["latest_json"])
            self.assertIn("temperature", latest)
            self.assertGreaterEqual(latest["temperature"], 20)
            self.assertLessEqual(latest["temperature"], 43)
        finally:
            conn.close()


class SceneMySQLTests(MySQLTestCase):
    def test_scene_import_events_and_isolated_plot_rebuild(self):
        from scene import db as scene_db
        from scene import orchard_layout as layout
        now = "2026-12-06T00:00:00"
        for plot_id in ("P01", "P02"):
            scene_db.import_plot(self.conn, {
                "plot_id": plot_id, "name": plot_id, "area_mu": 100.0,
                "dem_source": "SYNTHETIC_TEST", "block_size": 8,
            })
        rows = layout.to_tree_rows(
            layout.generate_trees(40.0, 30.0, 3.0, 4.0, 12, seed=7),
            plot_id="P01", updated_at=now)
        scene_db.import_trees(self.conn, rows)
        scene_db.import_trees(self.conn, [{**rows[0], "plot_id": "P02",
                                           "tree_id": "P02-T1"}])
        self.conn.commit()
        event = {
            "event_id": "EV-MYSQL-1", "plot_id": "P01",
            "tree_id": rows[0]["tree_id"], "category": "PEST", "severity": 3,
            "truth_label": "REAL", "status": "PENDING",
        }
        summary = scene_db.import_events(self.conn, [event], plot_id="P01")
        self.assertEqual(summary["events_inserted"], 1)
        self.conn.commit()
        with self.assertRaises(Exception):
            with self.conn.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO plot(plot_id,name,area_mu,dem_source) "
                    "VALUES('P-SMALL','small',1.8,'SYNTHETIC_TEST')")
        self.conn.rollback()
        with self.assertRaises(Exception):
            with self.conn.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO event(event_id,plot_id,tree_id,category,truth_label) "
                    "VALUES('EV-BAD','P01','NO-TREE','PEST','REAL')")
        self.conn.rollback()
        scene_db.replace_plot_content(self.conn, "P01")
        self.conn.commit()
        counts = table_counts(self.conn) if False else None
        with self.conn.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) AS n FROM tree WHERE plot_id='P01'")
            self.assertEqual(cursor.fetchone()["n"], 0)
            cursor.execute("SELECT COUNT(*) AS n FROM tree WHERE plot_id='P02'")
            self.assertEqual(cursor.fetchone()["n"], 1)
            cursor.execute("SELECT COUNT(*) AS n FROM plot")
            self.assertEqual(cursor.fetchone()["n"], 2)


class MigrationTests(MySQLTestCase):
    def test_legacy_sqlite_and_runtime_migration(self):
        from webplatform.migrate_mysql import migrate
        root = Path(tempfile.mkdtemp(prefix="mango_legacy_"))
        self.addCleanup(shutil.rmtree, root, True)
        db_path = root / "orchard.db"
        legacy = sqlite3.connect(db_path)
        legacy.executescript("""
        CREATE TABLE plot(plot_id TEXT PRIMARY KEY,name TEXT NOT NULL,area_mu REAL NOT NULL,
          dem_source TEXT NOT NULL,tree_count INT,block_size INT DEFAULT 8);
        CREATE TABLE tree(tree_id TEXT,plot_id TEXT,row_no INT,col_no INT,x REAL,y REAL,z REAL,
          height_m REAL,health_class INT,block_id TEXT,mesh_lod INT,updated_at TEXT,
          PRIMARY KEY(plot_id,tree_id));
        CREATE TABLE event(event_id TEXT,plot_id TEXT,tree_id TEXT,category TEXT,
          truth_label TEXT,severity INT,status TEXT,PRIMARY KEY(plot_id,event_id));
        INSERT INTO plot VALUES('P01','旧果园',100,'SYNTHETIC_TEST',2,8);
        INSERT INTO tree VALUES('T1','P01',1,1,0,0,1,3,1,'B01',0,'2026-12-06');
        INSERT INTO tree VALUES('T2','P01',1,2,3,0,1,3,1,'B01',0,'2026-12-06');
        INSERT INTO event VALUES('E1','P01','T1','PEST','REAL',2,'PENDING');
        """)
        legacy.commit()
        legacy.close()
        runtime = root / "runtime"
        (runtime / "telemetry").mkdir(parents=True)
        (runtime / "devices.json").write_text(json.dumps([{
            "id": "DEV-LEGACY-1", "name": "旧设备", "type": "sensor", "protocol": "HTTP",
            "token_hash": hashlib.sha256(b"legacy").hexdigest(), "telemetry_count": 99,
        }]), encoding="utf-8")
        (runtime / "telemetry" / "DEV-LEGACY-1.jsonl").write_text(
            '{"received_at":"2026-12-06T00:00:00+00:00","payload":{"temperature":21}}\n'
            '{"received_at":"2026-12-06T00:00:01+00:00","payload":{"temperature":22}}\n',
            encoding="utf-8")
        (runtime / "event_reviews.json").write_text(json.dumps({
            "g01:E1": {"status": "REVIEWED", "note": "旧备注", "reviewed_at": "2026-12-06",
                       "reviewer": "旧用户"}
        }), encoding="utf-8")
        (runtime / "missions.json").write_text(json.dumps([{
            "id": "MIS-LEGACY-1", "name": "旧任务", "status": "DRAFT_LOCAL"
        }]), encoding="utf-8")
        (runtime / "routes.json").write_text(json.dumps([{
            "id": "RTE-LEGACY-1", "name": "旧航线", "waypoints": [{"x": 0, "y": 0, "z": 5}]
        }]), encoding="utf-8")
        # 迁移器要求已有管理员，使用独立连接直接引导。
        from webplatform import auth
        now = auth.iso_now()
        with self.conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO app_user (username,display_name,role,password_hash,is_active,"
                "created_at,updated_at) VALUES ('migration_admin','管理员','ADMIN',%s,1,%s,%s)",
                (auth.hash_password("Admin-pass-2026"), now, now))
        self.conn.commit()
        report = migrate(db_path, runtime, self.config)
        self.assertTrue(report["passed"], report)
        self.assertTrue(report["runtime_verification"]["passed"])
        self.assertEqual(report["runtime_verification"]["tables"]["telemetry"]["source"], 2)
        self.assertEqual(report["counts"]["tree"], 2)
        self.assertEqual(report["counts"]["event"], 1)
        self.assertEqual(report["counts"]["telemetry"], 2)
        self.assertEqual(report["counts"]["event_review"], 1)
        # 修改迁移后的备注，重跑不得覆盖。
        with self.conn.cursor() as cursor:
            cursor.execute("UPDATE event_review SET note='新用户修改' WHERE review_key='g01:E1'")
        self.conn.commit()
        again = migrate(db_path, runtime, self.config)
        self.assertTrue(again["passed"])
        self.assertEqual(again["runtime_verification"]["tables"]["event_review"]["source"], 1)
        self.assertEqual(again["runtime_verification"]["tables"]["device"]["source"], 1)
        with self.conn.cursor() as cursor:
            cursor.execute("SELECT note FROM event_review WHERE review_key='g01:E1'")
            self.assertEqual(cursor.fetchone()["note"], "新用户修改")
            cursor.execute("SELECT telemetry_count FROM device WHERE id='DEV-LEGACY-1'")
            self.assertEqual(cursor.fetchone()["telemetry_count"], 2)
            # 用户在首次迁移后重开复核（删除），重跑旧 runtime 不得复活。
            cursor.execute("DELETE FROM event_review WHERE review_key='g01:E1'")
        self.conn.commit()
        third = migrate(db_path, runtime, self.config)
        self.assertTrue(third["passed"], third)
        self.assertEqual(
            third["runtime_verification"]["tables"]["event_review"]["deleted_after_migration"], 1)
        with self.conn.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) AS n FROM event_review WHERE review_key='g01:E1'")
            self.assertEqual(cursor.fetchone()["n"], 0)
        self.conn.commit()

        # 用户删除后又在平台重新复核同一事件，新行可以没有旧 source_key；
        # 核验按 review_key 识别，且不得用旧备注覆盖用户的新复核。
        with self.conn.cursor() as cursor:
            cursor.execute(
                "INSERT INTO event_review "
                "(review_key,group_no,event_id,status,note,reviewed_at,reviewer_name) "
                "VALUES ('g01:E1',1,'E1','REVIEWED','用户重新复核','2026-12-12','新用户')")
        self.conn.commit()
        fourth = migrate(db_path, runtime, self.config)
        self.assertTrue(fourth["passed"], fourth)
        with self.conn.cursor() as cursor:
            cursor.execute(
                "SELECT note,source_key FROM event_review WHERE review_key='g01:E1'")
            recreated = cursor.fetchone()
            self.assertEqual(recreated["note"], "用户重新复核")
            self.assertIsNone(recreated["source_key"])
        self.conn.commit()

        # 旧 JSON 后来新增的复核没有迁移台账，不得因 allow_existing 被跳过。
        reviews_path = runtime / "event_reviews.json"
        reviews = json.loads(reviews_path.read_text(encoding="utf-8"))
        reviews["g01:E2"] = {"status": "REVIEWED", "note": "新增旧复核",
                             "reviewed_at": "2026-12-07", "reviewer": "旧用户"}
        reviews_path.write_text(json.dumps(reviews, ensure_ascii=False), encoding="utf-8")
        fifth = migrate(db_path, runtime, self.config)
        self.assertTrue(fifth["passed"], fifth)
        self.assertEqual(fifth["inserted"]["runtime"]["event_review"], 1)
        self.assertEqual(
            fifth["runtime_verification"]["tables"]["event_review"]["source"], 2)
        with self.conn.cursor() as cursor:
            cursor.execute(
                "SELECT note FROM event_review WHERE review_key='g01:E2'")
            self.assertEqual(cursor.fetchone()["note"], "新增旧复核")
            cursor.execute(
                "SELECT COUNT(*) AS n FROM migration_item "
                "WHERE source_kind='RUNTIME_JSON' AND target_table='event_review'")
            self.assertEqual(cursor.fetchone()["n"], 2)
            # 构造“首次迁移应存在、实际却缺失且无台账”的坏目标，核验必须失败。
            cursor.execute("DELETE FROM event_review WHERE review_key='g01:E2'")
            cursor.execute(
                "DELETE FROM migration_item "
                "WHERE source_key='event_review:legacy:g01:E2'")
        self.conn.commit()
        from webplatform.migrate_mysql import verify_runtime
        bad_verification = verify_runtime(self.conn, {"event_review": [{
            "key": "legacy:g01:E2", "lookup_value": "g01:E2",
            "allow_missing": False,
            "values": {"review_key": "g01:E2", "group_no": 1, "event_id": "E2"},
        }]})
        self.assertFalse(bad_verification["passed"])
        self.assertEqual(bad_verification["tables"]["event_review"]["missing"], 1)
        self.assertEqual(bad_verification["tables"]["event_review"]["ledger_missing"], 1)

        # 迁移中途失败时，业务行与台账一起回滚；修好后续输入后必须重新插入，
        # 不能因为曾执行到该记录就把回滚后的缺失当作用户删除。
        failure_runtime = root / "failure_runtime"
        failure_runtime.mkdir()
        (failure_runtime / "event_reviews.json").write_text(json.dumps({
            "g01:E-ROLLBACK": {"status": "REVIEWED", "note": "应回滚"}
        }), encoding="utf-8")
        (failure_runtime / "missions.json").write_text("[{}]", encoding="utf-8")
        with self.assertRaises(Exception):
            migrate(None, failure_runtime, self.config)
        with self.conn.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS n FROM event_review WHERE review_key='g01:E-ROLLBACK'")
            self.assertEqual(cursor.fetchone()["n"], 0)
            cursor.execute(
                "SELECT COUNT(*) AS n FROM migration_item "
                "WHERE source_key='event_review:legacy:g01:E-ROLLBACK'")
            self.assertEqual(cursor.fetchone()["n"], 0)
        self.conn.commit()
        (failure_runtime / "missions.json").write_text("[]", encoding="utf-8")
        recovered = migrate(None, failure_runtime, self.config)
        self.assertTrue(recovered["passed"], recovered)
        self.assertEqual(recovered["inserted"]["runtime"]["event_review"], 1)

        # 缺少 id 的记录不能被静默跳过并报告成功。
        bad_runtime = root / "bad_runtime"
        bad_runtime.mkdir()
        (bad_runtime / "devices.json").write_text("[{}]", encoding="utf-8")
        with self.assertRaises(Exception):
            migrate(None, bad_runtime, self.config)


class HTTPTests(MySQLTestCase):
    def setUp(self):
        # 每个 HTTP 用例独立库，避免登录失败计数和固定用户名相互影响。
        from webplatform.db import create_database
        self.database = f"mango_test_{uuid.uuid4().hex[:16]}"
        self.config = test_config(self.database)
        create_database(self.config)
        self.conn = connect(self.config)
        initialize_schema(self.conn)
        import importlib.util
        from webplatform import auth
        server_path = Path(__file__).resolve().parents[1] / "platform" / "server.py"
        spec = importlib.util.spec_from_file_location("mango_platform_server", server_path)
        server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(server)
        self.server_module = server
        now = auth.iso_now()
        password_hash = auth.hash_password("Admin-pass-2026")
        with self.conn.cursor() as cursor:
            for username, role in (("http_admin", "ADMIN"), ("http_editor", "EDITOR"),
                                   ("http_viewer", "VIEWER")):
                cursor.execute(
                    "INSERT INTO app_user (username,display_name,role,password_hash,is_active,"
                    "created_at,updated_at) VALUES (%s,%s,%s,%s,1,%s,%s)",
                    (username, username, role, password_hash, now, now))
        self.conn.commit()
        server.SERVER_CONFIG.update({"mysql": self.config, "allowed_origin": None})
        server.COOKIE_SECURE = False
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.conn.close()
        admin = connect(test_config(""))
        try:
            with admin.cursor() as cursor:
                cursor.execute(f"DROP DATABASE IF EXISTS `{self.database}`")
            admin.commit()
        finally:
            admin.close()

    def request(self, method, path, body=None, cookies=None, csrf=None, token=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Accept": "application/json"}
        payload = None
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
        if cookies:
            headers["Cookie"] = cookies
        if csrf:
            headers["X-CSRF-Token"] = csrf
        if token:
            headers["X-Device-Token"] = token
        conn.request(method, path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        data = json.loads(raw) if raw else {}
        set_cookies = response.getheaders()
        conn.close()
        return response.status, data, set_cookies

    def login(self, username):
        status, data, headers = self.request("POST", "/api/auth/login", {
            "username": username, "password": "Admin-pass-2026"})
        self.assertEqual(status, 200, data)
        cookies = "; ".join(value.split(";", 1)[0] for key, value in headers
                            if key.lower() == "set-cookie")
        return cookies, data["csrf_token"]

    def test_concurrent_bad_logins_are_rate_limited(self):
        import http.client as http_client

        def attempt(_):
            conn = http_client.HTTPConnection("127.0.0.1", self.port, timeout=20)
            body = json.dumps({"username": "http_admin", "password": "wrong-password"}).encode()
            conn.request("POST", "/api/auth/login", body=body,
                         headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            response.read()
            status = response.status
            conn.close()
            return status

        with ThreadPoolExecutor(max_workers=10) as pool:
            statuses = list(pool.map(attempt, range(16)))
        self.assertIn(429, statuses, statuses)
        self.assertGreaterEqual(statuses.count(429), 6)

    def restart_http(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self.server_module.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def test_restart_persistence_and_review_ownership(self):
        cookies, csrf = self.login("http_editor")
        status, mission, _ = self.request(
            "POST", "/api/missions", {"name": "重启持久化任务"},
            cookies=cookies, csrf=csrf)
        self.assertEqual(status, 201, mission)
        status, device, _ = self.request(
            "POST", "/api/devices", {"name": "持久化设备", "protocol": "HTTP"},
            cookies=cookies, csrf=csrf)
        self.assertEqual(status, 201, device)
        status, review, _ = self.request(
            "POST", "/api/events/review",
            {"group": 1, "event_id": "EV-RESTART-1", "status": "REVIEWED",
             "note": "重启后保留"}, cookies=cookies, csrf=csrf)
        self.assertEqual(status, 200, review)
        self.restart_http()
        status, missions, _ = self.request("GET", "/api/missions", cookies=cookies)
        self.assertEqual(status, 200)
        self.assertTrue(any(item["id"] == mission["id"] for item in missions["items"]))
        status, devices, _ = self.request("GET", "/api/devices", cookies=cookies)
        self.assertTrue(any(item["id"] == device["id"] for item in devices["items"]))
        # 用真实 v1 事件再写一条复核，重启后必须能从事件 API 读回。
        status, first_events, _ = self.request("GET", "/api/events?group=1&pageSize=1",
                                                cookies=cookies)
        real_event_id = first_events["items"][0]["event_id"]
        status, _, _ = self.request(
            "POST", "/api/events/review",
            {"group": 1, "event_id": real_event_id, "status": "REVIEWED",
             "note": "API 重启后可见"}, cookies=cookies, csrf=csrf)
        self.assertEqual(status, 200)
        self.restart_http()
        status, events, _ = self.request(
            "GET", f"/api/events?group=1&q={real_event_id}", cookies=cookies)
        self.assertEqual(status, 200)
        matching = [item for item in events["items"] if item["event_id"] == real_event_id]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0]["platform_review"]["note"], "API 重启后可见")
        with self.conn.cursor() as cursor:
            cursor.execute("SELECT reviewed_by,reviewer_name,note FROM event_review "
                           "WHERE event_id='EV-RESTART-1'")
            row = cursor.fetchone()
            self.assertEqual(row["reviewer_name"], "http_editor")
            self.assertIsNotNone(row["reviewed_by"])
            cursor.execute("SELECT created_by FROM mission_draft WHERE id=%s", (mission["id"],))
            self.assertIsNotNone(cursor.fetchone()["created_by"])

    def test_login_rbac_csrf_and_device_ingest(self):
        status, data, _ = self.request("GET", "/api/devices")
        self.assertEqual(status, 401)
        status, _, _ = self.request("GET", "/scene-assets/orchard_overview.png")
        self.assertEqual(status, 401)
        status, _, _ = self.request("POST", "/api/auth/login", {
            "username": "http_admin", "password": "wrong-password"})
        self.assertEqual(status, 401)
        admin_cookies, admin_csrf = self.login("http_admin")
        status, data, _ = self.request("GET", "/api/users", cookies=admin_cookies)
        self.assertEqual(status, 200)
        viewer_cookies, viewer_csrf = self.login("http_viewer")
        status, data, _ = self.request("POST", "/api/missions", {"name": "越权任务"},
                                       cookies=viewer_cookies, csrf=viewer_csrf)
        self.assertEqual(status, 403)
        editor_cookies, editor_csrf = self.login("http_editor")
        status, data, _ = self.request("POST", "/api/missions", {"name": "编辑者任务"},
                                       cookies=editor_cookies)
        self.assertEqual(status, 403)  # 缺 CSRF
        status, mission, _ = self.request(
            "POST", "/api/missions", {"name": "编辑者任务"},
            cookies=editor_cookies, csrf=editor_csrf)
        self.assertEqual(status, 201, mission)
        status, device, _ = self.request(
            "POST", "/api/devices", {"name": "HTTP 测试设备", "protocol": "HTTP"},
            cookies=editor_cookies, csrf=editor_csrf)
        self.assertEqual(status, 201, device)
        token = device["token"]
        status, accepted, _ = self.request(
            "POST", f"/api/ingest/{device['id']}", {"temperature": 23},
            token="bad-token")
        self.assertEqual(status, 401)
        for _ in range(3):
            status, accepted, _ = self.request(
                "POST", f"/api/ingest/{device['id']}", {"temperature": 23}, token=token)
            self.assertEqual(status, 202, accepted)
        status, telemetry, _ = self.request(
            "GET", f"/api/devices/{device['id']}/telemetry", cookies=admin_cookies)
        self.assertEqual(status, 200)
        self.assertEqual(len(telemetry["items"]), 3)
        status, me, _ = self.request("GET", "/api/auth/me", cookies=viewer_cookies)
        self.assertEqual(me["user"]["role"], "VIEWER")
        status, _, _ = self.request(
            "POST", f"/api/users/{me['user']['id']}/update", {"is_active": "false"},
            cookies=admin_cookies, csrf=admin_csrf)
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
