#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""“芒”飞有序 Web 平台的 MySQL 业务 API、只读证据与设备接入服务。

默认仅监听 127.0.0.1；显式 --allow-network 才可监听局域网。事件归档、
飞行证据和验收报告只读；用户、设备、草稿、复核、遥测和审计写入 MySQL。
除 HTTP JSON 上报外，不模拟 MQTT、ROS 2、MAVLink 或真实飞行控制。
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import hmac
import importlib.util
import json
import mimetypes
import re
import secrets
import sys
import threading
import time
import traceback
from collections import Counter
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path

# 允许从 源码/platform 直接运行，也允许测试用 importlib 按文件加载；
# 必须在导入 PyMySQL/webplatform/live_control 前完成。
PLATFORM_DIR = Path(__file__).resolve().parent
_SOURCE_DIR_BOOTSTRAP = PLATFORM_DIR.parent
for _import_dir in (str(_SOURCE_DIR_BOOTSTRAP), str(PLATFORM_DIR)):
    if _import_dir not in sys.path:
        sys.path.insert(0, _import_dir)
try:
    import run as mango_run
    mango_run.bootstrap_deps()
except ImportError:
    _deps = _SOURCE_DIR_BOOTSTRAP / ".pydeps" / (
        f"win-cp{sys.version_info.major}{sys.version_info.minor}"
        if sys.platform.startswith("win") else
        f"linux-cp{sys.version_info.major}{sys.version_info.minor}"
    )
    if _deps.is_dir():
        sys.path.insert(0, str(_deps))

from webplatform import auth, repository
from webplatform.db import DatabaseError, MySQLConfig, connect, initialize_schema, mysql_version
import live_control
import experiment_store
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

SOURCE_DIR = PLATFORM_DIR.parent
RESULTS_DIR = SOURCE_DIR / "results"
EVENTS_DIR = SOURCE_DIR / "events" / "out"
SHOWCASE_DIR = SOURCE_DIR / "scene" / "showcase"
DIST_DIR = PLATFORM_DIR / "dist"
EVIDENCE_RUN_DIR = RESULTS_DIR / "sitl_runs" / "flight_square_20261211_042211"
BENCHMARK_DIR = RESULTS_DIR / "sitl_benchmark"

MAX_BODY_BYTES = 1024 * 1024
MAX_IMPORT_BYTES = 64 * 1024 * 1024
SESSION_COOKIE = "mango_session"
CSRF_COOKIE = "mango_csrf"
COOKIE_SECURE = False

GZIP_MIN_BYTES = 1024
COMPRESSIBLE_CONTENT_TYPES = frozenset({
    "text/html",
    "text/css",
    "text/plain",
    "text/javascript",
    "application/javascript",
    "application/json",
    "application/manifest+json",
    "application/xml",
    "text/xml",
    "image/svg+xml",
})


def is_compressible_type(content_type: str) -> bool:
    base = (content_type or "").split(";", 1)[0].strip().lower()
    return base in COMPRESSIBLE_CONTENT_TYPES


def accepts_gzip(header: str | None) -> bool:
    """按 Accept-Encoding 的 q 值判断客户端是否接受 gzip。"""
    if not header:
        return False
    explicit = None
    wildcard = None
    for item in header.split(","):
        parts = [part.strip() for part in item.split(";") if part.strip()]
        if not parts:
            continue
        coding = parts[0].lower()
        quality = 1.0
        for param in parts[1:]:
            key, _, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0.0
        if coding in {"gzip", "x-gzip"}:
            explicit = quality > 0
        elif coding == "*":
            wildcard = quality > 0
    if explicit is not None:
        return explicit
    return bool(wildcard)


def encode_body(body: bytes, content_type: str, accept_encoding: str | None,
                *, min_bytes: int = GZIP_MIN_BYTES) -> tuple[bytes, bool]:
    """按内容类型、阈值与 Accept-Encoding 协商 gzip；GLB/图片等已压缩资源保持原样。"""
    if (len(body) < min_bytes or not is_compressible_type(content_type)
            or not accepts_gzip(accept_encoding)):
        return body, False
    return gzip.compress(body, compresslevel=6, mtime=0), True


def etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    for token in header.split(","):
        token = token.strip()
        if token == "*":
            return True
        if token.startswith("W/"):
            token = token[2:].strip()
        if token == etag:
            return True
    return False


def parse_range_header(value: str | None, total: int):
    """解析单区间 bytes Range：返回 (start, end)、None（忽略）或 False（416）。"""
    if not value:
        return None
    raw = value.strip()
    if not raw.lower().startswith("bytes="):
        return None
    spec = raw[6:].strip()
    if "," in spec:
        return None
    first, sep, last = spec.partition("-")
    if not sep:
        return False
    try:
        if first == "":
            suffix = int(last)
            if suffix <= 0 or total <= 0:
                return False
            start = max(total - suffix, 0)
            end = total - 1
        else:
            start = int(first)
            end = int(last) if last else total - 1
    except ValueError:
        return False
    if start < 0 or start >= total or end < start:
        return False
    return start, min(end, total - 1)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def load_manifest():
    return read_json(EVENTS_DIR / "manifest_v1.json", {})


def _benchmark_fallback_rows():
    """summary_table.csv 未随仓库分发时，降级读取已跟踪的历史汇总，不编造缺失字段。"""
    midterm = read_json(RESULTS_DIR / "midterm_offline_status.json", {})
    bench = (midterm.get("runtime_evidence") or {}).get("benchmark") or {}
    rows = []
    for tier in sorted(bench):
        row = bench.get(tier) or {}
        rows.append({
            "tier": tier,
            "status": row.get("status"),
            "rtf_mean": row.get("rtf_mean"),
            "rtf_p10": row.get("rtf_p10"),
            "rtf_min": None,
            "duration_s": row.get("duration_s"),
            "elapsed_s": row.get("elapsed_s"),
            "measured_samples": row.get("measured_samples"),
            "cpu_mean_pct": None,
            "mem_peak_mb": None,
            "scope": row.get("scope"),
            "arm_requests_sent_by_driver": row.get("arm_requests_sent_by_driver"),
            "arming_state_evidence": row.get("arming_state_evidence"),
            "source": "midterm_offline_status.json#runtime_evidence.benchmark",
        })
    return rows


def load_benchmark():
    path = BENCHMARK_DIR / "summary_table.csv"
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        for row in rows:
            for key in ("rtf_mean", "rtf_p10", "rtf_min", "duration_s",
                        "cpu_mean_pct", "mem_peak_mb", "elapsed_s"):
                raw = row.get(key)
                if raw is None or str(raw).strip() == "":
                    row[key] = None
                    continue
                try:
                    row[key] = float(raw)
                except (TypeError, ValueError):
                    pass
            samples = row.get("measured_samples")
            if samples is None or str(samples).strip() == "":
                row["measured_samples"] = None
            else:
                try:
                    row["measured_samples"] = int(float(samples))
                except (TypeError, ValueError):
                    pass
            arm_flag = row.get("arm_requests_sent_by_driver")
            if isinstance(arm_flag, str) and arm_flag.strip().lower() in {"true", "false"}:
                row["arm_requests_sent_by_driver"] = arm_flag.strip().lower() == "true"
        return rows
    except FileNotFoundError:
        return _benchmark_fallback_rows()


def benchmark_meta():
    path = BENCHMARK_DIR / "summary_table.csv"
    if path.is_file():
        rows = load_benchmark()
        missing_fields = [
            field for field in ("rtf_min", "cpu_mean_pct", "mem_peak_mb")
            if rows and all(row.get(field) is None for row in rows)
        ]
        return {
            "source": "源码/results/sitl_benchmark/summary_table.csv",
            "degraded": False,
            "derived": True,
            "derivation_note": "源码/results/sitl_benchmark/README.md",
            "missing_files": [],
            "missing_fields": missing_fields,
            "note": "读取派生 CSV（源：midterm_offline_status.json#runtime_evidence.benchmark）；空白字段保持缺失，不编造。",
        }
    if _benchmark_fallback_rows():
        return {
            "source": "源码/results/midterm_offline_status.json#runtime_evidence.benchmark",
            "degraded": True,
            "missing_files": ["源码/results/sitl_benchmark/summary_table.csv"],
            "missing_fields": ["rtf_min", "cpu_mean_pct", "mem_peak_mb"],
            "note": "summary_table.csv 未随仓库分发；降级读取已跟踪的历史汇总，缺失明细不编造。",
        }
    return {
        "source": None,
        "degraded": True,
        "missing_files": ["源码/results/sitl_benchmark/summary_table.csv"],
        "missing_fields": ["rtf_min", "cpu_mean_pct", "mem_peak_mb"],
        "note": "性能基线证据缺失，未展示推算数据。",
    }


def evidence_summary(handoff, midterm, manifest, benchmark_rows):
    """汇总页面展示的历史证据数字，全部来自仓库已跟踪的 JSON/CSV，不硬编码。"""
    unit = midterm.get("unit_tests") or {}
    summary_text = str(unit.get("summary") or "")
    unit_match = re.search(r"Ran\s+(\d+)\s+tests", summary_text)
    unit_count = int(unit_match.group(1)) if unit_match else None
    stage1 = (midterm.get("runtime_evidence") or {}).get("stage1") or {}
    if not all(isinstance(stage1.get(key), int) for key in ("pass", "fail", "warn")):
        verified_text = str((handoff.get("verified") or {}).get("stage1_verify") or "")
        match = re.search(r"(\d+)\s*PASS\s*/\s*(\d+)\s*FAIL\s*/\s*(\d+)\s*WARN", verified_text)
        if match:
            stage1 = {"pass": int(match.group(1)), "fail": int(match.group(2)),
                      "warn": int(match.group(3))}
    totals = manifest.get("totals") or {}
    return {
        "unit_tests": {
            "count": unit_count,
            "passed": unit.get("passed"),
            "summary": summary_text or None,
            "generated_at": midterm.get("generated_at"),
            "source": "源码/results/midterm_offline_status.json#unit_tests",
        },
        "stage1": {
            "pass": stage1.get("pass"),
            "fail": stage1.get("fail"),
            "warn": stage1.get("warn"),
            "source": "源码/results/midterm_offline_status.json#runtime_evidence.stage1",
        },
        "events": {
            "groups": len(manifest.get("groups") or []) or totals.get("groups"),
            "total": totals.get("events"),
            "source": "源码/events/out/manifest_v1.json#totals",
        },
        "benchmark": {
            "tiers": len(benchmark_rows or []),
            "source": "源码/results/sitl_benchmark/summary_table.csv",
        },
        "handoff_note": (handoff.get("verified") or {}).get("offline_windows_and_wsl"),
    }


def live_orchard_summary():
    """读取现有 live-orchard 场景资产的关键计数，供页面显示而不写死 4,921/7 等数字。"""
    root = PLATFORM_DIR / "public" / "live-orchard"
    scene_manifest = read_json(root / "manifest.json", {})
    trees = read_json(root / "tree_instances.json", [])
    layout = (read_json(root / "drone_layout_v3.json", {})
              or read_json(root / "drone_layout_v2.json", {})
              or read_json(root / "drone_layout.json", {}))
    mission = read_json(
        SHOWCASE_DIR / "sculta_orchard_trial" / "orchard_mission.json", {}
    )
    zones = layout.get("zones") if isinstance(layout, dict) else []
    drones = layout.get("drones") if isinstance(layout, dict) else []
    tree_count = len(trees) if isinstance(trees, list) else (
        (scene_manifest.get("trees") or {}).get("count")
    )
    return {
        "tree_count": tree_count,
        "zones": len(zones or []),
        "pads": sum(len(zone.get("pads") or []) for zone in (zones or [])),
        "drones": len(drones or []),
        "waypoints": len(mission.get("waypoints_local") or []),
        "mission_id": mission.get("id"),
        "status": scene_manifest.get("status"),
        "sources": {
            "trees": "源码/platform/public/live-orchard/tree_instances.json",
            "layout": "源码/platform/public/live-orchard/drone_layout_v3.json",
            "mission": "源码/scene/showcase/sculta_orchard_trial/orchard_mission.json",
        },
    }


def historical_devices():
    multi = read_json(
        RESULTS_DIR / "multi_sitl" / "check_3_20261211_112020" / "isolation_summary.json",
        {},
    )
    midterm = read_json(RESULTS_DIR / "midterm_offline_status.json", {})
    multi_summary = (midterm.get("runtime_evidence") or {}).get("multi") or {}
    try:
        instance_count = int(multi_summary.get("instances") or 0)
    except (TypeError, ValueError):
        instance_count = 0
    devices = []
    for index in range(instance_count):
        item = (multi.get("instances") or {}).get(str(index), {})
        devices.append({
            "id": f"SITL-PX4-{index + 1:02d}",
            "name": f"PX4 仿真机 {index + 1:02d}",
            "type": "drone",
            "model": "PX4 v1.15.2 SITL",
            "protocol": "ROS2 / uXRCE-DDS",
            "status": "OFFLINE",
            "status_label": "当前未连接",
            "origin": "HISTORICAL_SITL",
            "system_id": item.get("status", {}).get("system_id", index + 1),
            "namespace": item.get("namespace", f"/px4_{index}"),
            "last_evidence_at": "2026-12-11T11:20:20+08:00",
            "location": "PX4 空场景；非果园",
            "verified": ["话题命名空间隔离", "只读位姿"] if item else [],
            "not_verified": ["多机起飞", "协同与冲突消解", "果园航线"],
        })
    return devices


def parse_local_position_track():
    """从真实 PX4 topic 文本提取约 10 Hz 的轨迹，不插值或伪造航点。"""
    path = EVIDENCE_RUN_DIR / "fmu_out_vehicle_local_position.txt"
    if not path.exists():
        return {"points": [], "source": str(path.name), "warning": "轨迹文件不存在"}
    points = []
    block = {}
    first_t = None
    last_kept_t = -10.0
    fields = ("timestamp", "x", "y", "z", "vx", "vy", "vz", "heading")

    def consume():
        nonlocal first_t, last_kept_t
        if not all(k in block for k in ("timestamp", "x", "y", "z")):
            block.clear()
            return
        t = (float(block["timestamp"]) / 1_000_000.0)
        if first_t is None:
            first_t = t
        rel = t - first_t
        if rel - last_kept_t >= 0.1:
            points.append({
                "t": round(rel, 3),
                "x": round(block["x"], 4),
                "y": round(block["y"], 4),
                "z": round(block["z"], 4),
                "vx": round(block.get("vx", 0.0), 4),
                "vy": round(block.get("vy", 0.0), 4),
                "vz": round(block.get("vz", 0.0), 4),
                "heading": round(block.get("heading", 0.0), 4),
            })
            last_kept_t = rel
        block.clear()

    with path.open(encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            if line == "---":
                consume()
                continue
            for key in fields:
                if line.startswith(key + ":"):
                    value = line.split(":", 1)[1].strip()
                    try:
                        block[key] = float(value)
                    except ValueError:
                        pass
                    break
        consume()
    return {
        "points": points,
        "source": "fmu_out_vehicle_local_position.txt",
        "coordinate_frame": "PX4 local NED；不是果园坐标或 UTM",
        "sampling": "由原始 topic 文本按至少 0.1 s 间隔抽样",
    }


_FLIGHT_CACHE = None


def flight_payload():
    global _FLIGHT_CACHE
    if _FLIGHT_CACHE is None:
        summary = read_json(EVIDENCE_RUN_DIR / "flight_summary.json", {})
        waypoints = read_json(EVIDENCE_RUN_DIR / "waypoints.json", {})
        track = parse_local_position_track()
        _FLIGHT_CACHE = {"summary": summary, "route": waypoints, "track": track}
    return _FLIGHT_CACHE


def events_payload(query, reviews=None):
    group_no = int(query.get("group", ["1"])[0])
    if not 1 <= group_no <= 30:
        raise ValueError("group 必须在 1~30 之间")
    manifest = load_manifest()
    groups = manifest.get("groups", [])
    if group_no > len(groups):
        raise FileNotFoundError("事件组不存在")
    group_info = groups[group_no - 1]
    path = EVENTS_DIR / group_info["file"]
    data = read_json(path, {})
    events = data.get("events", [])
    category = query.get("category", [""])[0].upper()
    truth = query.get("truth", [""])[0].upper()
    disposal = query.get("disposal", [""])[0].upper()
    action = query.get("action", [""])[0].upper()
    search = query.get("q", [""])[0].strip().lower()
    reviews = reviews if reviews is not None else {}

    filtered = []
    for event in events:
        if category and event.get("category") != category:
            continue
        if truth and event.get("truth_label") != truth:
            continue
        if disposal and event.get("disposal") != disposal:
            continue
        if action and event.get("action") != action:
            continue
        if search and search not in json.dumps(event, ensure_ascii=False).lower():
            continue
        item = dict(event)
        review = reviews.get(f"g{group_no:02d}:{event.get('event_id')}")
        item["platform_review"] = review
        filtered.append(item)

    page = max(1, int(query.get("page", ["1"])[0]))
    page_size = min(500, max(1, int(query.get("pageSize", ["12"])[0])))
    total = len(filtered)
    start = (page - 1) * page_size
    return {
        "group": group_no,
        "group_info": group_info,
        "seed": data.get("seed"),
        "lib_version": data.get("lib_version"),
        "policy": "v1_recheck",
        "policy_note": "旧 v1 事件按归档时的 RECHECK 口径展示；新生成器默认 suspected_spray15，不能回写本文件。",
        "total_in_group": len(events),
        "filtered_total": total,
        "page": page,
        "page_size": page_size,
        "items": filtered[start:start + page_size],
        "category_counts": dict(Counter(e.get("category") for e in events)),
        "truth_counts": dict(Counter(e.get("truth_label") for e in events)),
        "disposal_counts": dict(Counter(e.get("disposal") for e in events)),
        "action_counts": dict(Counter(e.get("action") for e in events)),
    }


def prescription_module():
    path = SOURCE_DIR / "events" / "prescription.py"
    spec = importlib.util.spec_from_file_location("mango_prescription", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def runtime_mode_payload():
    """全站运行模式：实时仿真 / 历史回放 / 离线实验，以及计算节点可达性。"""
    try:
        live = live_control.status()
    except Exception as exc:  # 状态读取失败也必须给出降级说明，而不是空白
        live = {"connected": False, "error": f"实时状态读取失败：{exc}"}
    connected = bool(live.get("connected")) and not live.get("status_stale")
    live_error = None
    if not connected:
        live_error = live.get("error") or (
            "实时状态已过期" if live.get("status_stale") else "控制网关未连接或状态快照缺失"
        )
    compute_notice = (
        "实时仿真计算节点在线，遥测由本机 SITL 控制网关提供。"
        if connected else
        "计算节点不可达：实时仿真遥测不可用，页面仅展示降级说明与只读历史/离线证据，不生成假数据。"
    )
    experiments = experiment_store.list_experiments()
    historical_experiments = [
        item for item in experiments
        if item.get("execution_mode") == "historical_replay"
    ]
    offline_experiments = [
        item for item in experiments
        if item.get("execution_mode") == "offline_experiment"
    ]
    archived_flight = bool(read_json(EVIDENCE_RUN_DIR / "flight_summary.json", {})) or (
        EVIDENCE_RUN_DIR / "fmu_out_vehicle_local_position.txt"
    ).is_file()
    historical_available = bool(historical_experiments) or archived_flight
    default_mode = (
        "realtime_simulation" if connected
        else "historical_replay" if historical_available
        else "offline_experiment"
    )
    modes = [
        {
            "id": "realtime_simulation",
            "label": "实时仿真",
            "display_label": "实时仿真",
            "available": connected,
            "degraded": not connected,
            "notice": compute_notice,
            "counts": {"live_run": 1 if connected else 0},
        },
        {
            "id": "historical_replay",
            "label": "历史回放",
            "display_label": "历史回放（非实时）",
            "available": historical_available,
            "degraded": False,
            "notice": "历史回放（非实时/只读）：只回放已归档记录，不下发控制指令，不与实时遥测混流。",
            "counts": {
                "experiments": len(historical_experiments),
                "archived_flight": archived_flight,
            },
        },
        {
            "id": "offline_experiment",
            "label": "离线实验",
            "display_label": "离线实验（非实时）",
            "available": bool(offline_experiments),
            "degraded": False,
            "notice": "离线实验（非实时）：批处理结果只读展示，不代表实时仿真或实机飞行。",
            "counts": {"experiments": len(offline_experiments)},
        },
    ]
    return {
        "default_mode": default_mode,
        "compute_node": {
            "name": "本地 SITL 计算节点",
            "reachable": connected,
            "degraded": not connected,
            "status": "online" if connected else "unreachable",
            "transport": live.get("transport"),
            "cached": bool(live.get("cached")),
            "status_stale": bool(live.get("status_stale")),
            "last_run_id": live.get("run_id"),
            "error": live_error,
            "notice": compute_notice,
        },
        "modes": modes,
        "experiments_total": len(experiments),
        "server_time": now_iso(),
    }


def parse_multipart_form(content_type: str, body: bytes):
    """解析单层 multipart/form-data，返回 (fields, files)。"""
    match = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', content_type or "", re.I)
    if not match:
        raise ValueError("multipart 请求缺少 boundary")
    boundary = (match.group(1) or match.group(2)).strip().encode("utf-8")
    fields: dict[str, str] = {}
    files: dict[str, dict] = {}
    for chunk in body.split(b"--" + boundary):
        if not chunk or chunk in (b"--", b"--\r\n"):
            continue
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        if chunk.endswith(b"\r\n"):
            chunk = chunk[:-2]
        if not chunk or chunk.startswith(b"--"):
            continue
        header_blob, separator, data = chunk.partition(b"\r\n\r\n")
        if not separator:
            continue
        disposition = ""
        for line in header_blob.decode("utf-8", "replace").split("\r\n"):
            if line.lower().startswith("content-disposition:"):
                disposition = line.split(":", 1)[1].strip()
                break
        name_match = re.search(r'name="([^"]*)"', disposition)
        if not name_match:
            continue
        name = name_match.group(1)
        file_match = re.search(r'filename="([^"]*)"', disposition)
        if file_match:
            files[name] = {"filename": file_match.group(1), "data": data}
        else:
            fields[name] = data.decode("utf-8", "replace")
    return fields, files


def bootstrap_payload(conn):
    manifest = load_manifest()
    handoff = read_json(RESULTS_DIR / "wsl_runtime_handoff.json", {})
    midterm = read_json(RESULTS_DIR / "midterm_offline_status.json", {})
    dem = read_json(RESULTS_DIR / "dem_candidate_26p5_101p7" / "mango_terrain_meta.json", {})
    candidate = read_json(SOURCE_DIR / "data" / "dem" / "candidate_area.json", {})
    showcase = read_json(SHOWCASE_DIR / "showcase_manifest.json", {})
    benchmark_rows = load_benchmark()
    reviews = repository.review_map(conn)
    return {
        "project": {
            "name": "“芒”飞有序",
            "full_name": "攀西山地芒果园低空航路网优化推演与数字孪生调度平台",
            "design_area_mu": 100,
            "design_tree_count": 4000,
            "semantic_unit": "单株 ID + 独立属性；几何允许低模与分块合并",
            "mode": "MYSQL_MULTIUSER_EVIDENCE_CONSOLE",
            "data_notice": "MySQL 中心库保存用户与业务记录；历史证据只读。尚未连接真实果园或完成公网安全部署。",
        },
        "manifest": {
            "totals": manifest.get("totals", {}),
            "group_count": len(manifest.get("groups", [])),
            "lib_version": manifest.get("lib_version"),
            "sha256_recorded": bool(manifest.get("groups")),
        },
        "handoff": handoff,
        "midterm": midterm,
        "evidence_summary": evidence_summary(handoff, midterm, manifest, benchmark_rows),
        "benchmark": benchmark_rows,
        "benchmark_meta": benchmark_meta(),
        "live_orchard": live_orchard_summary(),
        "runtime_modes": runtime_mode_payload(),
        "mqtt": live_control.mqtt_status(),
        "database": repository.business_summary(conn),
        "dem": {"meta": dem, "candidate": candidate},
        "showcase": showcase,
        "devices": historical_devices() + repository.list_devices(conn),
        "missions": mission_payload(conn)["items"],
        "review_count": len(reviews),
        "server_time": now_iso(),
    }


def mission_payload(conn):
    custom = repository.list_missions(conn)
    historical = {
        "id": "MIS-SITL-20261211-01",
        "name": "四航点 square 飞行验证",
        "type": "基础飞行验证",
        "device_id": "SITL-PX4-01",
        "status": "COMPLETED",
        "status_label": "历史记录完成",
        "origin": "REAL_PX4_SITL",
        "created_at": "2026-12-11T04:22:11+08:00",
        "duration_s": 45.584,
        "route_name": "SITL 当前 home 局部航线",
        "evidence_run": "flight_square_20261211_042211",
        "notice": "PX4 空场景，非果园航线；完成起飞、四航点、RTL、落地与 disarm。",
        "dispatch_enabled": False,
    }
    return {"items": [historical] + custom}


def route_payload(conn):
    saved = repository.list_routes(conn)
    source = read_json(EVIDENCE_RUN_DIR / "waypoints.json", {})
    builtin = {
        "id": "RTE-SITL-SQUARE",
        "name": "SITL 四航点验证航线",
        "origin": "HISTORICAL_SITL",
        "frame": source.get("frame", "ned"),
        "altitude_m": source.get("relative_altitude_m", 5),
        "data_origin": source.get("data_origin"),
        "notice": source.get("comment"),
        "waypoints": source.get("waypoints", []),
        "editable": False,
        "dispatch_enabled": False,
    }
    return {"items": [builtin] + saved}


class Handler(BaseHTTPRequestHandler):
    server_version = "MangoPlatform/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # 避免设备 token 或完整请求体进入日志；仅记录方法、路径和状态。
        if args and isinstance(args[0], str) and "requestline" in fmt and args[0].startswith("("):
            return
        print(f"[{self.log_date_time_string()}] {self.command} {urlparse(self.path).path} {args[1] if len(args) > 1 else ''}")

    def handle_one_request(self):
        try:
            return super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
            return

    def _cors(self):
        origin = self.headers.get("Origin", "")
        allowed = {
            "http://127.0.0.1:5173", "http://localhost:5173",
            "http://127.0.0.1:4173", "http://localhost:4173",
        }
        if SERVER_CONFIG.get("allowed_origin"):
            allowed.add(SERVER_CONFIG["allowed_origin"])
        if origin in allowed:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Access-Control-Allow-Headers",
                             "Content-Type, Authorization, X-Device-Token, X-CSRF-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _cookie(self, name: str, value: str, *, max_age: int | None = None,
                http_only: bool = True) -> str:
        parts = [f"{name}={value}", "Path=/", "SameSite=Lax"]
        if http_only:
            parts.append("HttpOnly")
        if COOKIE_SECURE:
            parts.append("Secure")
        if max_age is not None:
            parts.append(f"Max-Age={max_age}")
        return "; ".join(parts)

    def _clear_auth_cookies(self) -> list[str]:
        return [
            self._cookie(SESSION_COOKIE, "", max_age=0),
            self._cookie(CSRF_COOKIE, "", max_age=0, http_only=False),
        ]

    def _cookies(self) -> dict[str, str]:
        result = {}
        for item in self.headers.get("Cookie", "").split(";"):
            if "=" in item:
                key, value = item.split("=", 1)
                result[key.strip()] = value.strip()
        return result

    def _open_db(self):
        return connect(SERVER_CONFIG["mysql"])

    def _auth(self, conn, *, write: bool = False, allowed_roles=None):
        user, session = auth.require_user(conn, self._cookies().get(SESSION_COOKIE))
        if write:
            supplied = self.headers.get("X-CSRF-Token", "")
            cookie_csrf = self._cookies().get(CSRF_COOKIE, "")
            expected = session.get("csrf_token", "")
            if not supplied or not cookie_csrf or not expected or not (
                    hmac.compare_digest(supplied, expected)
                    and hmac.compare_digest(cookie_csrf, expected)):
                raise auth.Forbidden("CSRF 校验失败，请刷新页面后重试")
        if allowed_roles is not None:
            auth.require_role(user, allowed_roles)
        self.current_user = user
        self.current_session = session
        return user, session

    def _json(self, status, payload, extra_headers=None, set_cookies=None):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        content_type = "application/json; charset=utf-8"
        body, compressed = encode_body(body, content_type, self.headers.get("Accept-Encoding"))
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        for cookie in set_cookies or []:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def _live_stream(self):
        """只读 SSE：直接读取网关原子替换的本机快照，避免每连接调用 WSL。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self._cors()
        self.end_headers()
        self.close_connection = True
        last_signature = None
        last_heartbeat = 0.0
        while True:
            snapshot = live_control.read_session()
            if snapshot is None:
                snapshot = {
                    "connected": False,
                    "mode": "SITL_ONLY",
                    "error": "等待控制网关状态快照",
                    "server_time": time.time(),
                }
            snapshot = live_control.sse_status(snapshot)
            snapshot["stream_time"] = time.time()
            signature = (snapshot.get("run_id"), snapshot.get("odom_seq"),
                         snapshot.get("mission_state"), snapshot.get("server_time"),
                         snapshot.get("status_stale"), snapshot.get("connected"))
            now = time.time()
            if signature != last_signature or now - last_heartbeat >= 5:
                payload = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
                event = (f"event: status\ndata: {payload}\n\n").encode("utf-8")
                self.wfile.write(event)
                self.wfile.flush()
                last_signature = signature
                last_heartbeat = now
            time.sleep(0.5)

    def _error(self, status, message):
        self._json(status, {"error": message, "status": status})

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise ValueError("请求体超过 1 MB 限制")
        raw = self.rfile.read(length)
        text = raw.decode("utf-8")
        return json.loads(text, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"非法数值 {value}")))

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        conn = None
        try:
            if path == "/api/health":
                return self._json(200, {"ok": True, "service": "mango-platform",
                                         "time": now_iso(), "database": "MYSQL"})
            if not path.startswith("/api/"):
                if path.startswith("/scene-assets/"):
                    conn = self._open_db()
                    self._auth(conn)
                    return self._scene_asset(unquote(path.rsplit("/", 1)[-1]))
                return self._static(path)
            conn = self._open_db()
            if path == "/api/auth/me":
                resolved = auth.resolve_session(conn, self._cookies().get(SESSION_COOKIE))
                if resolved is None:
                    return self._json(200, {"user": None, "csrf_token": None},
                                      set_cookies=self._clear_auth_cookies())
                user, session = resolved
                return self._json(200, {"user": user, "csrf_token": session["csrf_token"]})
            user, session = self._auth(conn)
            if path == "/api/bootstrap":
                return self._json(200, {**bootstrap_payload(conn), "current_user": user})
            if path == "/api/flight":
                return self._json(200, flight_payload())
            if path == "/api/live/status":
                drone_id = query.get("drone_id", [None])[0]
                fleet = query.get("fleet", ["0"])[0] in {"1", "true", "yes"}
                return self._json(200, live_control.status(drone_id=drone_id, fleet=fleet))
            if path == "/api/live/fleet":
                return self._json(200, live_control.fleet_status(refresh=True))
            if path == "/api/live/orchard-mission":
                mission_id = query.get("mission_id", [None])[0]
                return self._json(200, live_control.orchard_mission(mission_id))
            if path == "/api/live/stream":
                return self._live_stream()
            if path == "/api/live/audit":
                auth.require_role(user, auth.WRITE_ROLES)
                limit = min(300, max(1, int(query.get("limit", ["100"])[0])))
                drone_id = query.get("drone_id", [None])[0]
                return self._json(200, live_control.audit(limit, drone_id=drone_id))
            if path.startswith("/api/live/requests/"):
                auth.require_role(user, auth.WRITE_ROLES)
                request_id = unquote(path.rsplit("/", 1)[-1])
                drone_id = query.get("drone_id", [None])[0]
                return self._json(200, live_control.request_status(request_id, drone_id))
            if path == "/api/live/mqtt":
                return self._json(200, {
                    **live_control.mqtt_status(),
                    "devices": live_control.mqtt_devices(),
                })
            if path.startswith("/api/live/mqtt/") and path.endswith("/telemetry"):
                device_id = unquote(path.split("/")[4])
                limit = min(100, max(1, int(query.get("limit", ["30"])[0])))
                return self._json(200, live_control.mqtt_telemetry(device_id, limit))
            if path == "/api/events":
                return self._json(200, events_payload(query, repository.review_map(conn)))
            if path == "/api/runtime-mode":
                return self._json(200, runtime_mode_payload())
            if path == "/api/experiments":
                mode_filter = query.get("mode", [""])[0].strip()
                items = experiment_store.list_experiments()
                if mode_filter:
                    items = [item for item in items if item.get("execution_mode") == mode_filter]
                return self._json(200, {
                    "items": items,
                    "count": len(items),
                    "archive_dir": experiment_store.public_archive_dir(),
                    "mode_labels": experiment_store.MODE_DISPLAY_LABELS,
                    "notice": "只读展示已通过统一实验格式校验的归档结果；历史回放必须带“历史回放（非实时/只读）”标注。",
                })
            if path.startswith("/api/experiments/"):
                parts = [unquote(part) for part in path.split("/") if part]
                if len(parts) == 4:
                    return self._json(
                        200, experiment_store.get_experiment(parts[2], parts[3])
                    )
                if len(parts) >= 6 and parts[4] == "download":
                    target = experiment_store.resolve_experiment_file(
                        parts[2], parts[3], "/".join(parts[5:])
                    )
                    return self._send_experiment_file(target)
                return self._error(404, "接口不存在")
            if path == "/api/trees":
                plot_id = query.get("plot_id", ["P01"])[0]
                page = max(1, int(query.get("page", ["1"])[0]))
                page_size = min(200, max(1, int(query.get("pageSize", ["25"])[0])))
                search = query.get("q", [""])[0].strip()[:60]
                return self._json(200, repository.list_trees(
                    conn, plot_id=plot_id, page=page, page_size=page_size, search=search))
            if path == "/api/missions":
                return self._json(200, mission_payload(conn))
            if path == "/api/routes":
                return self._json(200, route_payload(conn))
            if path.startswith("/api/devices/") and path.endswith("/telemetry"):
                device_id = unquote(path.split("/")[3])
                limit = min(200, max(1, int(query.get("limit", ["50"])[0])))
                return self._json(200, self._telemetry(conn, device_id, limit))
            if path == "/api/devices":
                return self._json(200, {"items": repository.list_devices(conn)})
            if path == "/api/users":
                auth.require_role(user, {"ADMIN"})
                return self._json(200, {"items": auth.list_users(conn)})
            if path == "/api/audit":
                auth.require_role(user, {"ADMIN"})
                limit = min(500, max(1, int(query.get("limit", ["100"])[0])))
                return self._json(200, {"items": auth.list_audit(conn, limit)})
            if path == "/api/evidence/bundle":
                return self._json(200, {
                    "exported_at": now_iso(),
                    "notice": "仅索引现有证据，不重新执行 SITL 或离线测试。",
                    "handoff": read_json(RESULTS_DIR / "wsl_runtime_handoff.json", {}),
                    "midterm": read_json(RESULTS_DIR / "midterm_offline_status.json", {}),
                    "benchmark": load_benchmark(),
                    "benchmark_meta": benchmark_meta(),
                    "flight_summary": read_json(EVIDENCE_RUN_DIR / "flight_summary.json", {}),
                })
            return self._error(404, "接口不存在")
        except auth.AuthError as exc:
            return self._error(exc.status, str(exc))
        except live_control.LiveControlError as exc:
            return self._error(exc.status, str(exc))
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            return self._error(400, f"请求参数有误：{exc}")
        except FileNotFoundError as exc:
            return self._error(404, str(exc) or "资源不存在")
        except DatabaseError as exc:
            print("DATABASE ERROR", str(exc))
            return self._error(503, f"MySQL 不可用或配置有误：{exc}")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # 客户端已断开时无法再写错误响应，不应打印成服务内部故障。
            return
        except Exception as exc:
            print("API ERROR", type(exc).__name__, str(exc))
            return self._error(500, "服务处理失败，请查看控制台")
        finally:
            if conn is not None:
                conn.close()

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        conn = None
        body = {}
        try:
            if path == "/api/experiments/import":
                conn = self._open_db()
                ip = self.client_address[0]
                user, session = self._auth(
                    conn, write=True, allowed_roles=auth.WRITE_ROLES
                )
                return self._import_experiment(conn, user, ip)
            body = self._read_json()
            if not path.startswith("/api/"):
                return self._error(404, "接口不存在")
            conn = self._open_db()
            ip = self.client_address[0]
            if path == "/api/auth/login":
                return self._login(conn, body, ip)
            if path.startswith("/api/ingest/"):
                device_id = unquote(path.rsplit("/", 1)[-1])
                return self._ingest(conn, device_id, body)
            user, session = self._auth(conn, write=True)
            if path == "/api/auth/logout":
                with conn.cursor() as cursor:
                    cursor.execute("UPDATE user_session SET revoked_at=%s WHERE id=%s",
                                   (auth.iso_now(), session["id"]))
                auth.audit(conn, user=user, action="AUTH_LOGOUT", object_type="SESSION",
                           object_id=session["id"], result="SUCCESS", ip=ip)
                conn.commit()
                return self._json(200, {"ok": True},
                                   set_cookies=self._clear_auth_cookies())
            if path == "/api/auth/password":
                auth.change_own_password(
                    conn, user=user, session_id=session["id"],
                    current_password=str(body.get("current_password", "")),
                    new_password=str(body.get("new_password", "")), ip=ip,
                )
                conn.commit()
                return self._json(200, {"ok": True, "notice": "密码已修改，其他会话已退出"})
            if path == "/api/users":
                auth.require_role(user, {"ADMIN"})
                created = auth.create_user(
                    conn, actor=user, username=body.get("username"),
                    password=str(body.get("password", "")),
                    display_name=body.get("display_name"), role=body.get("role"),
                )
                conn.commit()
                return self._json(201, {"user": created})
            match = re.fullmatch(r"/api/users/(\d+)/(update|reset-password)", path)
            if match:
                auth.require_role(user, {"ADMIN"})
                user_id, action = int(match.group(1)), match.group(2)
                if action == "update":
                    changes = {key: body[key] for key in
                               ("display_name", "role", "is_active") if key in body}
                    updated = auth.update_user(conn, actor=user, user_id=user_id,
                                               changes=changes, ip=ip)
                    conn.commit()
                    return self._json(200, {"user": updated})
                auth.reset_password(conn, actor=user, user_id=user_id,
                                    new_password=str(body.get("new_password", "")), ip=ip)
                conn.commit()
                return self._json(200, {"ok": True})
            if path == "/api/devices":
                auth.require_role(user, auth.WRITE_ROLES)
                return self._create_device(conn, body, user, ip)
            if path == "/api/events/review":
                auth.require_role(user, auth.WRITE_ROLES)
                return self._review_event(conn, body, user, ip)
            if path == "/api/missions":
                auth.require_role(user, auth.WRITE_ROLES)
                return self._create_mission(conn, body, user, ip)
            if path == "/api/routes":
                auth.require_role(user, auth.WRITE_ROLES)
                return self._create_route(conn, body, user, ip)
            if path == "/api/prescription/test":
                return self._prescription_test(body)
            if path == "/api/live/fleet-rtl":
                auth.require_role(user, auth.WRITE_ROLES)
                try:
                    result = live_control.fleet_rtl(body)
                except live_control.LiveControlError as exc:
                    auth.audit(conn, user=user, action="FLIGHT_FLEET_RTL",
                              object_type="SITL_FLEET", object_id=None,
                              result="REJECTED" if exc.status < 500 else "UNAVAILABLE",
                              ip=ip, detail={"error": str(exc)[:300]}, commit=True)
                    conn.commit()
                    return self._error(exc.status, str(exc))
                fleet_audit = {
                    "time": time.time(), "user_id": user.get("id"),
                    "username": user.get("username"),
                    "action": "FLIGHT_FLEET_RTL", "object_type": "SITL_FLEET",
                    "request_id": result.get("batch_id"), "run_id": result.get("run_id"),
                    "result": "ACCEPTED" if result.get("all_accepted") else "PARTIAL",
                    "ip": ip, "mode": "SITL_ONLY",
                    "drone_count": result.get("drone_count"),
                    "accepted_count": result.get("accepted_count"),
                    "delivery": result.get("delivery"),
                    "drone_results": [
                        {"drone_id": row.get("drone_id"),
                         "request_id": row.get("request_id"), "ok": row.get("ok")}
                        for row in result.get("results", [])
                    ],
                }
                try:
                    auth.audit(conn, user=user, action="FLIGHT_FLEET_RTL",
                              object_type="SITL_FLEET", object_id=result.get("batch_id"),
                              result=fleet_audit["result"], ip=ip,
                              detail={"run_id": result.get("run_id"),
                                      "drone_count": result.get("drone_count"),
                                      "accepted_count": result.get("accepted_count"),
                                      "delivery": result.get("delivery")}, commit=True)
                    conn.commit()
                except Exception as audit_exc:
                    conn.rollback()
                    fleet_audit["result"] += "_AUDIT_FALLBACK"
                    fleet_audit["audit_error"] = type(audit_exc).__name__
                    live_control.write_platform_audit_fallback(fleet_audit)
                    result["platform_audit"] = "FALLBACK_JSONL"
                return self._json(202, result)
            if path == "/api/live/command":
                auth.require_role(user, auth.WRITE_ROLES)
                action = str(body.get("action", ""))
                request_id = str(body.get("request_id") or "")
                drone_id = str(body.get("drone_id") or "") or None
                try:
                    result = live_control.send_command(action, body)
                except live_control.LiveControlError as exc:
                    auth.audit(conn, user=user, action=f"FLIGHT_{action.upper()}",
                              object_type="SITL_FLIGHT", object_id=exc.request_id or request_id or None,
                              result="REJECTED" if exc.status < 500 else "UNAVAILABLE",
                              ip=ip, detail={"error": str(exc)[:300],
                                             "drone_id": exc.drone_id or drone_id}, commit=True)
                    conn.commit()
                    return self._error(exc.status, str(exc))
                audit_entry = {
                    "time": time.time(), "user_id": user.get("id"),
                    "username": user.get("username"),
                    "action": f"FLIGHT_{action.upper()}",
                    "object_type": "SITL_FLIGHT",
                    "request_id": result.get("request_id"),
                    "result": "ACCEPTED", "ip": ip, "mode": "SITL_ONLY",
                    "drone_id": result.get("drone_id"), "run_id": result.get("run_id"),
                    "delivery": result.get("delivery"),
                    "gateway_status": result.get("status"),
                }
                try:
                    auth.audit(conn, user=user, action=audit_entry["action"],
                              object_type="SITL_FLIGHT",
                              object_id=result.get("request_id"),
                              result="ACCEPTED", ip=ip,
                              detail={"mode": "SITL_ONLY",
                                      "drone_id": result.get("drone_id"),
                                      "run_id": result.get("run_id"),
                                      "delivery": result.get("delivery"),
                                      "gateway_status": result.get("status")}, commit=True)
                    conn.commit()
                except Exception as audit_exc:
                    # 飞控可能已经执行；不能把审计库故障伪装成命令失败，更不能
                    # 触发操作员换 ID 重发。独立 JSONL 保留可追溯降级记录。
                    conn.rollback()
                    audit_entry["result"] = "ACCEPTED_AUDIT_FALLBACK"
                    audit_entry["audit_error"] = type(audit_exc).__name__
                    live_control.write_platform_audit_fallback(audit_entry)
                    result["platform_audit"] = "FALLBACK_JSONL"
                return self._json(202, result)
            return self._error(404, "接口不存在")
        except auth.AuthError as exc:
            if path in {"/api/live/command", "/api/live/fleet-rtl"} and conn is not None:
                self._audit_live_auth_failure(conn, path, body, ip, exc)
            return self._error(exc.status, str(exc))
        except PermissionError as exc:
            if path in {"/api/live/command", "/api/live/fleet-rtl"} and conn is not None:
                self._audit_live_auth_failure(conn, path, body, ip, exc)
            return self._error(403 if "CSRF" in str(exc) else 401, str(exc))
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            return self._error(400, f"请求内容有误：{exc}")
        except FileNotFoundError as exc:
            return self._error(404, str(exc) or "资源不存在")
        except DatabaseError as exc:
            print("DATABASE ERROR", str(exc))
            return self._error(503, f"MySQL 不可用或配置有误：{exc}")
        except Exception as exc:
            if exc.__class__.__name__ == "IntegrityError":
                conn.rollback() if conn is not None else None
                return self._error(409, "数据冲突或违反数据库约束，请检查唯一标识和关联记录")
            print("POST ERROR", type(exc).__name__, str(exc))
            traceback.print_exc()
            return self._error(500, "服务处理失败，请查看控制台")
        finally:
            if conn is not None:
                conn.close()

    def _read_raw_body(self, limit: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError as exc:
            raise ValueError("Content-Length 非法") from exc
        if length <= 0:
            return b""
        if length > limit:
            raise ValueError(f"请求体超过 {limit // (1024 * 1024)} MB 限制")
        return self.rfile.read(length)

    def _audit_experiment_import(self, conn, user, ip, result, detail):
        try:
            auth.audit(
                conn, user=user, action="EXPERIMENT_IMPORT",
                object_type="EXPERIMENT", object_id=detail.get("object_id"),
                result=result, ip=ip, detail=detail, commit=True,
            )
            conn.commit()
        except Exception as audit_exc:
            try:
                conn.rollback()
            except Exception:
                pass
            print("EXPERIMENT_IMPORT_AUDIT_ERROR", type(audit_exc).__name__)

    def _import_experiment(self, conn, user, ip):
        content_type = self.headers.get("Content-Type") or ""
        lower_type = content_type.lower()
        imported_by = user.get("username")
        try:
            if lower_type.startswith("multipart/form-data"):
                raw = self._read_raw_body(MAX_IMPORT_BYTES)
                fields, files = parse_multipart_form(content_type, raw)
                upload = files.get("file") or next(iter(files.values()), None)
                if upload is not None:
                    if not upload["filename"].lower().endswith(".zip"):
                        raise experiment_store.ExperimentImportError("仅支持上传 .zip 实验包")
                    result = experiment_store.import_zip_bytes(
                        upload["data"], upload["filename"], imported_by=imported_by
                    )
                elif fields.get("source_path"):
                    result = experiment_store.import_from_directory(
                        fields["source_path"], imported_by=imported_by
                    )
                else:
                    raise experiment_store.ExperimentImportError(
                        "请选择 .zip 实验包或填写服务器目录 source_path"
                    )
            elif lower_type.startswith("application/zip"):
                raw = self._read_raw_body(MAX_IMPORT_BYTES)
                filename = unquote(self.headers.get("X-Filename", "experiment.zip"))
                result = experiment_store.import_zip_bytes(
                    raw, filename, imported_by=imported_by
                )
            else:
                body = self._read_json()
                if body.get("source_path"):
                    result = experiment_store.import_from_directory(
                        str(body["source_path"]), imported_by=imported_by
                    )
                elif body.get("task_path") and body.get("result_dir"):
                    result = experiment_store.import_from_paths(
                        body["task_path"], body["result_dir"], imported_by=imported_by
                    )
                else:
                    raise experiment_store.ExperimentImportError(
                        "请提供 source_path，或 task_path + result_dir，或上传 zip 压缩包"
                    )
        except experiment_store.ExperimentImportError as exc:
            self._audit_experiment_import(
                conn, user, ip, "FAILED",
                {"error": str(exc)[:300], "errors": exc.errors[:20]},
            )
            return self._json(exc.status, {
                "error": str(exc),
                "errors": exc.errors,
                "validation": exc.report,
                "status": exc.status,
            })
        except ValueError as exc:
            self._audit_experiment_import(
                conn, user, ip, "FAILED", {"error": str(exc)[:300]}
            )
            return self._error(400, f"导入请求有误：{exc}")
        experiment = result["experiment"]
        self._audit_experiment_import(
            conn, user, ip, "SUCCESS",
            {"object_id": f"{experiment['task_id']}/{experiment['run_id']}",
             "task_id": experiment["task_id"], "run_id": experiment["run_id"],
             "execution_mode": experiment.get("execution_mode"),
             "source_type": experiment.get("source", {}).get("type")},
        )
        return self._json(201, {
            "ok": True,
            "experiment": experiment,
            "validation": result["validation"],
            "replaced": result["replaced"],
        })

    def _send_experiment_file(self, target: Path):
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".log":
            content_type = "text/plain; charset=utf-8"
        elif target.suffix == ".json":
            content_type = "application/json; charset=utf-8"
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", f'inline; filename="{target.name}"')
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _audit_live_auth_failure(self, conn, path, body, ip, exc):
        """CSRF/角色/会话拒绝也留审计；不记录 Token、密码或完整请求体。"""
        try:
            request_id = str(body.get("request_id") or "")
            if not re.fullmatch(r"[A-Za-z0-9_.:-]{8,100}", request_id):
                request_id = None
            actor = getattr(self, "current_user", None)
            action = "FLEET_RTL" if path == "/api/live/fleet-rtl" \
                else str(body.get("action") or "unknown")[:24]
            drone_id = str(body.get("drone_id") or "")[:80] or None
            auth.audit(conn, user=actor, action=f"FLIGHT_{action.upper()}",
                       object_type="SITL_FLEET" if path.endswith("/fleet-rtl") else "SITL_FLIGHT",
                       object_id=request_id, result="REJECTED", ip=ip,
                       detail={"stage": "authentication_or_authorization",
                               "drone_id": drone_id,
                               "error": str(exc)[:200]}, commit=True)
            conn.commit()
        except Exception as audit_exc:
            conn.rollback()
            print("LIVE_AUTH_AUDIT_ERROR", type(audit_exc).__name__)

    def _login(self, conn, body, ip):
        username = str(body.get("username", "")).strip()[:64]
        password = str(body.get("password", ""))
        with auth.login_rate_limited_attempt(conn, username, ip):
            with conn.cursor() as cursor:
                cursor.execute("SELECT * FROM app_user WHERE username=%s", (username,))
                row = cursor.fetchone()
            valid = bool(row and row.get("is_active") and auth.verify_password(
                password, row.get("password_hash", "")))
            auth.record_login_attempt(conn, username, ip, valid)
            if not valid:
                # 未知用户也记录审计，但不记录密码或用户输入的敏感内容。
                audit_user = auth.public_user(row) if row else None
                auth.audit(conn, user=audit_user, action="AUTH_LOGIN",
                           object_type="SESSION", result="FAILED", ip=ip,
                           detail={"username": username}, commit=True)
                raise auth.Unauthorized("用户名或密码错误，或账号已停用")
            user = auth.public_user(row)
            raw_token, csrf_token, _ = auth.create_session(
                conn, user, ip, self.headers.get("User-Agent"))
            auth.audit(conn, user=user, action="AUTH_LOGIN", object_type="SESSION",
                       result="SUCCESS", ip=ip, commit=True)
        cookies = [
            self._cookie(SESSION_COOKIE, raw_token, max_age=12 * 3600),
            self._cookie(CSRF_COOKIE, csrf_token, max_age=12 * 3600, http_only=False),
        ]
        return self._json(200, {"user": user, "csrf_token": csrf_token},
                          set_cookies=cookies)

    def _create_device(self, conn, body, user, ip):
        result, _ = repository.create_device(conn, body=body, user=user)
        conn.commit()
        return self._json(201, result)

    def _ingest(self, conn, device_id, payload):
        token = ""
        header = self.headers.get("Authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
        token = token or self.headers.get("X-Device-Token", "").strip()
        idempotency_key = self.headers.get("Idempotency-Key", "").strip() or None
        try:
            result, inserted = repository.ingest_telemetry(
                conn, device_id=device_id, payload=payload,
                remote=self.client_address[0], token=token, source_key=idempotency_key,
            )
        except PermissionError as exc:
            row = repository.get_device_row(conn, device_id)
            if row is not None and row.get("protocol") != "HTTP":
                return self._error(409, str(exc))
            return self._error(401, str(exc))
        conn.commit()
        return self._json(202, {"accepted": True, "duplicate": not inserted,
                                 "device_id": device_id, **result})

    def _telemetry(self, conn, device_id, limit):
        if repository.get_device_row(conn, device_id) is None:
            if device_id.startswith("SITL-"):
                return self._json(200, {"items": [], "notice": "历史 SITL 证据请在驾驶舱回放；当前没有实时遥测。"})
            raise FileNotFoundError("设备不存在")
        return self._json(200, {"items": repository.list_telemetry(conn, device_id, limit)})

    def _review_event(self, conn, body, user, ip):
        try:
            group_no = int(body.get("group", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError("group 必须是整数") from exc
        event_id = str(body.get("event_id", "")).strip()
        status = body.get("status", "REVIEWED")
        if not 1 <= group_no <= 30 or not event_id:
            raise ValueError("group 与 event_id 不能为空")
        if status not in {"REVIEWED", "IGNORED", "REOPENED"}:
            raise ValueError("不支持的复核状态")
        note = str(body.get("note", "")).strip()[:1000]
        review = repository.upsert_review(
            conn, group_no=group_no, event_id=event_id, status=status,
            note=note, user=user, ip=ip,
        )
        conn.commit()
        return self._json(200, {"ok": True, "review": review,
                                 "notice": "复核记录保存于 MySQL，未修改事件库 v1。"})

    def _create_mission(self, conn, body, user, ip):
        mission = repository.create_mission(conn, body=body, user=user, ip=ip)
        conn.commit()
        return self._json(201, mission)

    def _create_route(self, conn, body, user, ip):
        route = repository.create_route(conn, body=body, user=user, ip=ip)
        conn.commit()
        return self._json(201, route)

    def _prescription_test(self, body):
        module = prescription_module()
        policy = body.get("policy", module.DEFAULT_DISPOSITION_POLICY)
        result = module.prescribe(
            body.get("disposal"), int(body.get("severity")), body.get("truth_label"), policy
        )
        return self._json(200, {
            "action": result.action,
            "dose_factor": result.dose_factor,
            "requires_recheck": result.requires_recheck,
            "policy": policy,
            "dose_version": module.DOSE_VERSION,
            "notice": "仅调用现有处方映射进行试算；不会生成已执行记录或下发喷施指令。",
        })

    def _scene_asset(self, filename):
        if not re.fullmatch(r"[\w\-. ()]+\.(?:png|jpg|jpeg|webp|glb)", filename, re.I):
            return self._error(400, "不支持的场景资源")
        path = (SHOWCASE_DIR / filename).resolve()
        if path.parent != SHOWCASE_DIR.resolve() or not path.is_file():
            return self._error(404, "场景资源不存在")
        size = path.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "public, max-age=3600")
        self._cors()
        self.end_headers()
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                self.wfile.write(chunk)

    def _if_modified_since(self, mtime: float) -> bool:
        header = self.headers.get("If-Modified-Since")
        if not header:
            return False
        try:
            since = parsedate_to_datetime(header)
        except (TypeError, ValueError, IndexError):
            return False
        if since is None:
            return False
        if since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)
        return int(mtime) <= int(since.timestamp())

    def _if_range_allows(self, base_etag: str, gzip_etag: str, last_modified: str) -> bool:
        value = (self.headers.get("If-Range") or "").strip()
        if not value:
            return True
        if value.startswith('"') or value.startswith("W/"):
            token = value[2:].strip() if value.startswith("W/") else value
            return token in {base_etag, gzip_etag}
        return value == last_modified

    def _static(self, path):
        if not DIST_DIR.exists():
            return self._json(503, "前端尚未构建。请先在 platform 目录执行 npm run build，或运行 Vite 开发服务。")
        relative = path.lstrip("/")
        candidate = (DIST_DIR / relative).resolve()
        dist_resolved = DIST_DIR.resolve()
        if relative and candidate.is_file() and dist_resolved in candidate.parents:
            file_path = candidate
        elif path.startswith(("/live-orchard/", "/assets/", "/scene-assets/")):
            # 静态资源缺失必须返回 404；回退 index.html 会让 JSON/图片以
            # HTTP 200 + text/html 伪装成功，进而触发难以定位的前端降级。
            return self._error(404, "静态资源不存在")
        else:
            file_path = DIST_DIR / "index.html"
        if not file_path.exists():
            return self._error(404, "页面不存在")
        try:
            stat = file_path.stat()
        except OSError:
            return self._error(404, "页面不存在")
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        compressible = is_compressible_type(content_type)
        accept_encoding = self.headers.get("Accept-Encoding")
        would_gzip = (compressible and stat.st_size >= GZIP_MIN_BYTES
                      and accepts_gzip(accept_encoding))
        etag_base = f"{stat.st_mtime_ns:x}-{stat.st_size:x}"
        base_etag = f'"{etag_base}"'
        gzip_etag = f'"{etag_base}-gzip"'
        last_modified = formatdate(stat.st_mtime, usegmt=True)
        if file_path.suffix in {".html", ".json"}:
            cache_control = "no-cache"
        elif path.startswith("/assets/"):
            # Vite 构建产物带内容哈希，可长期缓存。
            cache_control = "public, max-age=31536000, immutable"
        else:
            cache_control = "public, max-age=3600"

        full_etag = gzip_etag if would_gzip else base_etag
        if_none_match = self.headers.get("If-None-Match")
        not_modified = (etag_matches(if_none_match, full_etag) if if_none_match is not None
                        else self._if_modified_since(stat.st_mtime))
        if not_modified:
            self.send_response(304)
            self.send_header("ETag", full_etag)
            self.send_header("Last-Modified", last_modified)
            self.send_header("Cache-Control", cache_control)
            if compressible:
                self.send_header("Vary", "Accept-Encoding")
            self.end_headers()
            return

        range_bounds = None
        range_header = self.headers.get("Range")
        if range_header and self._if_range_allows(base_etag, gzip_etag, last_modified):
            parsed_range = parse_range_header(range_header, stat.st_size)
            if parsed_range is False:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{stat.st_size}")
                self.send_header("Content-Length", "0")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", base_etag)
                self.send_header("Last-Modified", last_modified)
                if compressible:
                    self.send_header("Vary", "Accept-Encoding")
                self.end_headers()
                return
            range_bounds = parsed_range

        use_gzip = would_gzip and range_bounds is None
        etag = gzip_etag if use_gzip else base_etag
        body = file_path.read_bytes()
        if range_bounds is not None:
            start, end = range_bounds
            body = body[start:end + 1]
            self.send_response(206)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Range", f"bytes {start}-{end}/{stat.st_size}")
        else:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
        if use_gzip:
            body = gzip.compress(body, compresslevel=6, mtime=0)
            self.send_header("Content-Encoding", "gzip")
        if compressible:
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", etag)
        self.send_header("Last-Modified", last_modified)
        self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


SERVER_CONFIG: dict = {"mysql": None, "allowed_origin": None}


def main():
    global COOKIE_SECURE
    parser = argparse.ArgumentParser(description="芒飞有序 MySQL 多用户 Web 平台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--allow-network", action="store_true",
                        help="允许监听非回环地址；仅限可信局域网，不得直接暴露公网")
    parser.add_argument("--secure-cookies", action="store_true",
                        help="HTTPS 反向代理部署时给会话 Cookie 加 Secure")
    parser.add_argument("--allowed-origin", default=None,
                        help="局域网前端来源，例如 http://192.168.1.20:5173")
    parser.add_argument("--init-db", action="store_true",
                        help="可选：启动前用当前连接幂等建表；生产运行账号通常只有 DML，"
                             "应改用管理员连接先执行 webplatform.manage init-db")
    args = parser.parse_args()
    loopback = {"127.0.0.1", "localhost", "::1"}
    if args.host not in loopback and not (args.allow_network and args.host == "0.0.0.0"):
        parser.error("非回环监听必须显式使用 --host 0.0.0.0 --allow-network")
    try:
        config = MySQLConfig.from_env()
        conn = connect(config)
        try:
            version = mysql_version(conn)
            if args.init_db:
                initialize_schema(conn)
            with conn.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) AS n FROM app_user WHERE is_active=1 AND role='ADMIN'")
                admins = int(cursor.fetchone()["n"])
        finally:
            conn.close()
    except DatabaseError as exc:
        parser.exit(2, f"MySQL 启动检查失败：{exc}\n请先配置 MANGO_MYSQL_* 并执行 init-db。\n")
    if admins == 0:
        parser.exit(2, "中心库没有有效管理员；请先运行 webplatform.manage create-admin。\n")
    SERVER_CONFIG.update({"mysql": config, "allowed_origin": args.allowed_origin})
    COOKIE_SECURE = bool(args.secure_cookies)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"芒飞有序平台已启动：{url}")
    print(f"MySQL：{config.public_dict()}（版本 {version}）")
    print(f"证据目录：{RESULTS_DIR}")
    print("按 Ctrl+C 停止；" + ("正在监听局域网，请勿直接暴露公网。" if args.host == "0.0.0.0"
                               else "服务仅监听本机回环地址。"))
    if not args.no_browser:
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止平台服务…")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
