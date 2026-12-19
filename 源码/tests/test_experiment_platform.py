#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台实验导入、历史回放标注与运行模式接口测试（不依赖 MySQL/浏览器）。"""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

SOURCE_DIR = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = SOURCE_DIR / "experiments" / "examples"
if str(SOURCE_DIR / "platform") not in sys.path:
    sys.path.insert(0, str(SOURCE_DIR / "platform"))

import experiment_store  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "mango_platform_server_experiments", SOURCE_DIR / "platform" / "server.py"
)
server = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = server
_spec.loader.exec_module(server)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_package(
    root: Path,
    *,
    task_id: str = "TASK-20261220-PLANNING-001",
    run_id: str = "RUN-20261220-PLANNING-001",
    mode: str = "offline_experiment",
    display_label: str | None = None,
    replay_notice: str = "历史回放：非实时、只读，仅用于回放已归档记录。",
    replay_source: str = "源码/results/archived_replay_demo",
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(EXAMPLES_DIR / "sample_result", root, dirs_exist_ok=True)
    task = json.loads((EXAMPLES_DIR / "sample_task.json").read_text(encoding="utf-8"))
    task["task_id"] = task_id
    task["execution_mode"] = mode
    (root / "task.json").write_text(
        json.dumps(task, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for name in ("metrics.json", "trajectories.json", "events.json"):
        data = json.loads((root / name).read_text(encoding="utf-8"))
        data["task_id"] = task_id
        data["run_id"] = run_id
        (root / name).write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["task_id"] = task_id
    manifest["run_id"] = run_id
    manifest["task_type"] = task["task_type"]
    manifest["execution_mode"] = mode
    manifest["is_historical_replay"] = mode == "historical_replay"
    if display_label is not None:
        manifest["display_label"] = display_label
    if mode == "historical_replay":
        manifest["display_label"] = display_label or "历史回放（非实时）· 合成演示"
        manifest["replay_notice"] = replay_notice
        manifest["replay_source"] = replay_source
    entries = []
    for item in manifest.get("files", []):
        rel = item["path"]
        target = root / rel
        if target.is_file():
            entries.append({
                "path": rel,
                "bytes": target.stat().st_size,
                "sha256": _sha256(target),
            })
    manifest["files"] = entries
    metrics = json.loads((root / "metrics.json").read_text(encoding="utf-8"))
    trajectories = json.loads((root / "trajectories.json").read_text(encoding="utf-8"))
    events = json.loads((root / "events.json").read_text(encoding="utf-8"))
    manifest["result_summary"] = {
        "metrics_count": len(metrics["metrics"]),
        "trajectory_count": len(trajectories["trajectories"]),
        "event_count": len(events["events"]),
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return root


def zip_directory(root: Path) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(root).as_posix())
    return buffer.getvalue()


class ExperimentStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive = self.tmp / "archive"

    def tearDown(self):
        self._tmp.cleanup()

    def test_import_directory_archives_validated_package_and_lists_parameters(self):
        package = build_package(self.tmp / "package")
        result = experiment_store.import_from_directory(
            package, archive_root=self.archive, imported_by="editor1"
        )
        self.assertFalse(result["replaced"])
        self.assertTrue(result["validation"]["ok"])
        experiment = result["experiment"]
        self.assertEqual(experiment["task_id"], "TASK-20261220-PLANNING-001")
        self.assertEqual(experiment["run_id"], "RUN-20261220-PLANNING-001")
        self.assertEqual(experiment["algorithm"], "astar_grid_demo")
        self.assertEqual(experiment["random_seed"], 20261220)
        self.assertEqual(experiment["scene_version"], "demo_synthetic_40m_v1")
        self.assertEqual(experiment["uav_count"], 1)
        self.assertEqual(experiment["execution_mode"], "offline_experiment")
        self.assertTrue(experiment["validation"]["ok"])
        self.assertEqual(experiment["source"]["type"], "server_directory")
        self.assertEqual(experiment["source"]["imported_by"], "editor1")

        run_dir = self.archive / experiment["task_id"] / experiment["run_id"]
        for name in (
            "task.json", "manifest.json", "metrics.json", "trajectories.json",
            "events.json", "experiment.log", "validation_report.json", "import_meta.json",
        ):
            self.assertTrue((run_dir / name).is_file(), name)
        self.assertTrue((run_dir / "checkpoint" / "checkpoint.json").is_file())

        items = experiment_store.list_experiments(self.archive)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["metrics_count"], 5)
        self.assertEqual(items[0]["trajectory_count"], 1)
        self.assertEqual(items[0]["event_count"], 3)

        detail = experiment_store.get_experiment(
            experiment["task_id"], experiment["run_id"], archive_root=self.archive
        )
        self.assertEqual(len(detail["metrics"]), 5)
        self.assertEqual(detail["trajectories"]["coordinate_frame"], "local_enu_demo_2d")
        self.assertEqual(len(detail["trajectories"]["trajectories"]), 1)
        self.assertEqual(len(detail["events_document"]["events"]), 3)
        self.assertIn("astar_grid_demo", detail["log"])
        self.assertEqual(detail["task"]["parameters"]["grid_size"], 21)

    def test_validation_failure_returns_specific_reason_and_does_not_archive(self):
        package = build_package(self.tmp / "bad")
        metrics_path = package / "metrics.json"
        metrics_path.write_text(metrics_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
        with self.assertRaises(experiment_store.ExperimentImportError) as caught:
            experiment_store.import_from_directory(package, archive_root=self.archive)
        error = caught.exception
        self.assertEqual(error.status, 400)
        self.assertFalse(error.report["ok"])
        self.assertTrue(error.errors)
        self.assertTrue(any("SHA-256" in item or "字节数" in item for item in error.errors))
        self.assertEqual(experiment_store.list_experiments(self.archive), [])
        self.assertFalse((self.archive / "TASK-20261220-PLANNING-001").exists())

    def test_zip_import_rejects_path_traversal_and_accepts_valid_archive(self):
        package = build_package(self.tmp / "zipped")
        payload = zip_directory(package)
        result = experiment_store.import_zip_bytes(
            payload, "demo_result.zip", archive_root=self.archive, imported_by="admin"
        )
        self.assertEqual(result["experiment"]["source"]["type"], "zip_upload")
        self.assertEqual(result["experiment"]["source"]["ref"], "demo_result.zip")
        self.assertTrue(result["experiment"]["validation"]["ok"])

        bad_buffer = io.BytesIO()
        with zipfile.ZipFile(bad_buffer, "w") as archive:
            archive.writestr("../escape.txt", "nope")
        with self.assertRaises(experiment_store.ExperimentImportError) as caught:
            experiment_store.import_zip_bytes(
                bad_buffer.getvalue(), "bad.zip", archive_root=self.archive
            )
        self.assertIn("越界", str(caught.exception))
        with self.assertRaises(experiment_store.ExperimentImportError):
            experiment_store.import_zip_bytes(b"not a zip", "bad.zip", archive_root=self.archive)

    def test_historical_replay_requires_and_surfaces_non_realtime_readonly_notice(self):
        package = build_package(
            self.tmp / "historical",
            task_id="TASK-HIST-REPLAY-001",
            run_id="RUN-HIST-REPLAY-001",
            mode="historical_replay",
        )
        result = experiment_store.import_from_directory(package, archive_root=self.archive)
        experiment = result["experiment"]
        self.assertTrue(experiment["is_historical_replay"])
        self.assertIn("历史回放", experiment["display_label"])
        self.assertIn("历史回放", experiment["mode_display_label"])
        self.assertIn("非实时", experiment["replay_notice"])
        self.assertIn("只读", experiment["replay_notice"])
        self.assertTrue(experiment["replay_source"])

        bad_package = build_package(
            self.tmp / "historical_bad",
            task_id="TASK-HIST-BAD-001",
            run_id="RUN-HIST-BAD-001",
            mode="historical_replay",
            replay_notice="历史回放，只读。",
        )
        with self.assertRaises(experiment_store.ExperimentImportError) as caught:
            experiment_store.import_from_directory(bad_package, archive_root=self.archive)
        joined = "\n".join(caught.exception.errors)
        self.assertIn("非实时", joined)

    def test_import_same_run_replaces_archive_atomically(self):
        package = build_package(self.tmp / "replace")
        first = experiment_store.import_from_directory(package, archive_root=self.archive)
        self.assertFalse(first["replaced"])
        second = experiment_store.import_from_directory(package, archive_root=self.archive)
        self.assertTrue(second["replaced"])
        self.assertEqual(len(experiment_store.list_experiments(self.archive)), 1)
        leftovers = list((self.archive / "TASK-20261220-PLANNING-001").glob(".old-*"))
        self.assertEqual(leftovers, [])

    def test_resolve_file_blocks_traversal(self):
        package = build_package(self.tmp / "files")
        experiment_store.import_from_directory(package, archive_root=self.archive)
        target = experiment_store.resolve_experiment_file(
            "TASK-20261220-PLANNING-001", "RUN-20261220-PLANNING-001",
            "experiment.log", archive_root=self.archive,
        )
        self.assertTrue(target.is_file())
        for bad in ("../manifest.json", "checkpoint/../../manifest.json", "/etc/passwd", "a\\b"):
            with self.assertRaises((ValueError, FileNotFoundError)):
                experiment_store.resolve_experiment_file(
                    "TASK-20261220-PLANNING-001", "RUN-20261220-PLANNING-001",
                    bad, archive_root=self.archive,
                )


class FakeConn:
    def close(self):
        return None

    def commit(self):
        return None

    def rollback(self):
        return None


class QuietHandler(server.Handler):
    def log_message(self, fmt, *args):
        return


class ExperimentHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        cls.httpd.daemon_threads = True
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive = self.tmp / "archive"
        self.role = "ADMIN"
        self.csrf = "test-csrf-token"
        self.live_status = {
            "connected": False,
            "mode": "SITL_ONLY",
            "error": "控制网关未连接",
        }
        self.patches = [
            patch.object(server, "connect", lambda cfg: FakeConn()),
            patch.object(server, "SERVER_CONFIG", {"mysql": object(), "allowed_origin": None}),
            patch.object(experiment_store, "EXPERIMENTS_DIR", self.archive),
            patch.object(server.live_control, "status", side_effect=lambda *a, **k: self.live_status),
            patch.object(server.auth, "audit", lambda *a, **k: None),
            patch.object(server.auth, "require_user", side_effect=self._require_user),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self._tmp.cleanup()

    def _require_user(self, conn, raw):
        return (
            {"id": 1, "username": "tester", "display_name": "测试员", "role": self.role},
            {"id": "session-1", "csrf_token": self.csrf},
        )

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        request_headers = {
            "Cookie": f"mango_session=raw; mango_csrf={self.csrf}",
            "X-CSRF-Token": self.csrf,
            **(headers or {}),
        }
        if isinstance(body, (dict, list)):
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        else:
            raw = body
        conn.request(method, path, body=raw, headers=request_headers)
        response = conn.getresponse()
        payload = response.read()
        status = response.status
        response_headers = response.getheaders()
        conn.close()
        return status, response_headers, payload

    def json_response(self, method, path, body=None, headers=None):
        status, _, payload = self.request(method, path, body=body, headers=headers)
        return status, json.loads(payload.decode("utf-8"))

    def test_import_list_detail_download_and_runtime_mode_http_flow(self):
        status, payload = self.json_response("GET", "/api/experiments")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"], [])

        package = build_package(self.tmp / "http_package")
        status, payload = self.json_response(
            "POST", "/api/experiments/import", {"source_path": str(package)}
        )
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["validation"]["ok"])
        self.assertEqual(payload["experiment"]["algorithm"], "astar_grid_demo")

        status, listing = self.json_response("GET", "/api/experiments")
        self.assertEqual(status, 200)
        self.assertEqual(listing["count"], 1)
        item = listing["items"][0]
        self.assertEqual(item["random_seed"], 20261220)
        self.assertEqual(item["uav_count"], 1)
        self.assertTrue(item["validation"]["ok"])
        self.assertEqual(item["source"]["type"], "server_directory")

        status, detail = self.json_response(
            "GET", "/api/experiments/TASK-20261220-PLANNING-001/RUN-20261220-PLANNING-001"
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(detail["trajectories"]["trajectories"]), 1)
        self.assertEqual(len(detail["metrics"]), 5)

        status, headers, raw = self.request(
            "GET",
            "/api/experiments/TASK-20261220-PLANNING-001/RUN-20261220-PLANNING-001/download/experiment.log",
        )
        self.assertEqual(status, 200)
        self.assertIn(b"astar_grid_demo", raw)
        self.assertTrue(any(
            key.lower() == "content-type" and "text/plain" in value.lower()
            for key, value in headers
        ))

        status, mode = self.json_response("GET", "/api/runtime-mode")
        self.assertEqual(status, 200)
        self.assertFalse(mode["compute_node"]["reachable"])
        self.assertIn("计算节点不可达", mode["compute_node"]["notice"])
        modes = {item["id"]: item for item in mode["modes"]}
        self.assertFalse(modes["realtime_simulation"]["available"])
        self.assertEqual(modes["offline_experiment"]["counts"]["experiments"], 1)
        self.assertEqual(mode["default_mode"], "offline_experiment")

        self.live_status = {"connected": True, "transport": "LOCAL_ATOMIC_SESSION", "run_id": "live-1"}
        status, mode = self.json_response("GET", "/api/runtime-mode")
        self.assertTrue(mode["compute_node"]["reachable"])
        self.assertEqual(mode["default_mode"], "realtime_simulation")
        modes = {item["id"]: item for item in mode["modes"]}
        self.assertTrue(modes["realtime_simulation"]["available"])

    def test_http_import_validation_error_returns_reasons_and_viewer_is_forbidden(self):
        package = build_package(self.tmp / "bad_package")
        (package / "events.json").write_text("{}", encoding="utf-8")
        status, payload = self.json_response(
            "POST", "/api/experiments/import", {"source_path": str(package)}
        )
        self.assertEqual(status, 400)
        self.assertTrue(payload["errors"])
        self.assertIn("events", "\n".join(payload["errors"]))
        self.assertEqual(experiment_store.list_experiments(self.archive), [])

        self.role = "VIEWER"
        good = build_package(self.tmp / "viewer_package")
        status, payload = self.json_response(
            "POST", "/api/experiments/import", {"source_path": str(good)}
        )
        self.assertEqual(status, 403)
        self.assertEqual(experiment_store.list_experiments(self.archive), [])

    def test_http_import_requires_csrf_and_accepts_multipart_zip(self):
        package = build_package(self.tmp / "multipart")
        zip_bytes = zip_directory(package)
        boundary = "----mango-test-boundary"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="demo.zip"\r\n'
            "Content-Type: application/zip\r\n\r\n"
        ).encode("utf-8") + zip_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        status, payload = self.json_response(
            "POST", "/api/experiments/import", body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "X-CSRF-Token": "wrong-token",
            },
        )
        self.assertEqual(status, 403)
        self.assertIn("CSRF", payload["error"])

        status, payload = self.json_response(
            "POST", "/api/experiments/import", body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["experiment"]["source"]["type"], "zip_upload")
        self.assertEqual(payload["experiment"]["source"]["ref"], "demo.zip")

    def test_http_historical_replay_available_switches_default_mode(self):
        package = build_package(
            self.tmp / "hist_package",
            task_id="TASK-HIST-001",
            run_id="RUN-HIST-001",
            mode="historical_replay",
        )
        status, payload = self.json_response(
            "POST", "/api/experiments/import", {"source_path": str(package)}
        )
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload["experiment"]["is_historical_replay"])
        status, mode = self.json_response("GET", "/api/runtime-mode")
        self.assertEqual(mode["default_mode"], "historical_replay")
        modes = {item["id"]: item for item in mode["modes"]}
        self.assertTrue(modes["historical_replay"]["available"])
        self.assertEqual(modes["historical_replay"]["counts"]["experiments"], 1)


if __name__ == "__main__":
    unittest.main()
