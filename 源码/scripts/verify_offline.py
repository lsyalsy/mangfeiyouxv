#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中期前软件包的一键离线验收。

在 Windows/macOS/Linux 均可运行，只要求 Python 3.10+、NumPy、SciPy、Pillow
以及可选的 PyYAML（ROS 配置静态测试需要）。不要求 ROS 2、Gazebo、PX4、GDAL
或真实图库。

用法（项目根目录）：
    D:\\SoftWare\\Anaconda\\anaconda\\python.exe 源码\\scripts\\verify_offline.py
    python3 源码/scripts/verify_offline.py

退出码：
    0  所有离线测试与软件冒烟通过；外部依赖仍单独列为 BLOCKED_EXTERNAL
    1  测试或软件冒烟失败，需要修复代码
    2  Python 版本/源码目录等运行前提不满足

注意：本脚本不验收真实 DEM 质量、真实识别精度、RTF、SITL/HITL 飞行或中期
完成率。外部阻塞不等于软件失败，但绝不能写成 PASS。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

SCRIPT_PATH = Path(__file__).resolve()
SOURCE_ROOT = SCRIPT_PATH.parents[1]
PROJECT_ROOT = SOURCE_ROOT.parent

# 工作区指定的 trae_env 可能没有 site-packages 写权限；项目内
# .pydeps/<平台>-cpXYZ 用于把二进制依赖留在 D 盘。必须同时按操作系统和
# CPython 次版本隔离：Windows 的 .pyd 不能被 WSL/Linux 加载，cp312 也不能
# 遮蔽 cp314 解释器自带的 NumPy/SciPy。
DEPS_ROOT = SOURCE_ROOT / ".pydeps"

def _dep_tag(version: str) -> str:
    if sys.platform.startswith("win"):
        platform_tag = "win"
    elif sys.platform.startswith("linux"):
        platform_tag = "linux"
    elif sys.platform == "darwin":
        platform_tag = "macos"
    else:
        # 未知平台不加 cp 前缀过滤，避免误删用户路径；只使用解释器平台名。
        platform_tag = sys.platform.split("-")[0]
    return f"{platform_tag}-cp{version}"

PYTHON_DEPS = DEPS_ROOT / _dep_tag(f"{sys.version_info.major}{sys.version_info.minor}")

def _is_managed_dep(path: Path) -> bool:
    return path.parent == DEPS_ROOT and path.name.startswith(("win-cp", "linux-cp", "macos-cp"))

def _is_other_cpython_dep(path_text: str) -> bool:
    try:
        path = Path(path_text)
    except (OSError, ValueError):
        return False
    return _is_managed_dep(path) and path.name != PYTHON_DEPS.name

# 即使外部环境继承了别的 cpXYZ，也不能在依赖预检前污染当前解释器。
sys.path[:] = [entry for entry in sys.path if not _is_other_cpython_dep(entry)]
pythonpath_entries = [
    entry for entry in os.environ.get("PYTHONPATH", "").split(os.pathsep)
    if entry and not _is_other_cpython_dep(entry)
]
if PYTHON_DEPS.is_dir():
    sys.path.insert(0, str(PYTHON_DEPS))
    pythonpath_entries.insert(0, str(PYTHON_DEPS))
os.environ["PYTHONPATH"] = os.pathsep.join(pythonpath_entries)

RESULTS_DIR = SOURCE_ROOT / "results"
STATUS_PATH = RESULTS_DIR / "midterm_offline_status.json"
LOG_PATH = RESULTS_DIR / "offline_unittest.log"


EXTERNAL_BLOCKERS = [
    {
        "id": "EXT-DEM",
        "status": "BLOCKED_EXTERNAL",
        "item": "真实样地 DEM、UTM 范围、原点与南北朝向",
        "reason": "当前结果目录没有可核验的候选 DEM 处理与结构检查证据；真实样地边界、原点、行向和南北朝向仍需确认。",
        "unblock": "下载 ALOS PALSAR 12.5 m 或 GLO-30/SRTM，提供 UTM bounds，在 Ubuntu 运行 dem/build_terrain.py 并加载 Gazebo 核对朝向。",
        "milestone": "2026.12—2027.01",
    },
    {
        "id": "EXT-SCENE-ASSETS",
        "status": "BLOCKED_EXTERNAL",
        "item": "真实实拍树皮/树冠贴图、台地阶坎与障碍物位置",
        "reason": "当前 GLB 为参数化低模几何，不含真实实拍材质，也不是逐棵复刻。",
        "unblock": "取得授权后采集/整理贴图，用影像判读电杆、拉线、索道、水管；在 Gazebo 检查视觉、碰撞和冷启动。",
        "milestone": "2027.01—2027.03",
    },
    {
        "id": "EXT-POINTCLOUD",
        "status": "BLOCKED_EXTERNAL",
        "item": "真实点云、单木真值与分割/冠层精度",
        "reason": "只有合成林分回归；真实 F1、树高误差、冠幅/体积误差尚未评测。",
        "unblock": "提供带坐标单位和地面基准的 LAS/LAZ/XYZ/PLY，以及每株位置、树高、冠幅实测真值；运行 pointcloud.cli real --truth。",
        "milestone": "2027.02",
    },
    {
        "id": "EXT-GALLERY",
        "status": "BLOCKED_EXTERNAL",
        "item": "五类实拍图库、OOD 集、双标注与园主书面授权",
        "reason": "未提供真实图片和授权；空库报告显示各类缺口，不能训练或报告识别精度。",
        "unblock": "按 PEST≥500、DISEASE≥500、GROWTH≥300、FOREIGN≥200、FIRE≥100、OOD≥300 图片下限采集并标注，放入 train/val/test 后运行 gallery_audit。",
        "milestone": "2027.02—2027.04",
    },
    {
        "id": "EXT-DETECTION",
        "status": "BLOCKED_EXTERNAL",
        "item": "真实检测/OOD 模型与 Precision/Recall/FPR/AUROC",
        "reason": "当前只有指标计算工具和手算/随机向量测试，没有训练好的模型或独立预测集。",
        "unblock": "完成训练、INT8 量化与独立实拍集预测，导出 y_true,y_score,ood_true,ood_score CSV 后运行 evaluate_predictions。",
        "milestone": "2027.03—2027.04",
    },
    {
        "id": "EXT-ROS-BUILD",
        "status": "PENDING_UBUNTU",
        "item": "ROS 2 Jazzy colcon 构建、消息 QoS 与 ros_gz 话题联调",
        "reason": "当前结果目录没有一致的注入器 time/pose 实测摘要；离线逻辑测试不能替代 colcon、ROS 2 或 PX4 联调。",
        "unblock": "在 Ubuntu 24.04 安装锁定版本，匹配 px4_msgs，colcon build 两个包，按桥接 YAML 验证 /clock、里程计、图像和设定值。",
        "milestone": "2027.03—2027.04",
    },
    {
        "id": "EXT-SITL",
        "status": "PENDING_UBUNTU",
        "item": "PX4 SITL 起飞、航点、到位、悬停、RTL 与失效保护",
        "reason": "当前结果目录没有同时满足 PASS 摘要、ULog 和控制器 COMPLETE 日志的单机飞行证据；不能仅凭启动或离线状态机判定飞行通过。",
        "unblock": "从 auto_start=false 监听模式开始，依次单机悬停、正方形航点、超时/RTL、定位丢失；保存 bag 与日志。",
        "milestone": "2027.03—2027.04",
    },
    {
        "id": "EXT-MULTI",
        "status": "PENDING_UBUNTU",
        "item": "双机/三机 SITL 命名空间、端口与话题隔离",
        "reason": "当前结果目录没有满足三实例、只读桥接样本和 sysid/状态检查的隔离摘要；脚本静态检查不等于多机实测。",
        "unblock": "先双机同时起飞且话题不串，再三机；记录实例端口、ROS 命名空间和资源占用。本项不等于 5 月后的航路网冲突消解算法验收。",
        "milestone": "2027.04",
    },
    {
        "id": "EXT-HITL",
        "status": "BLOCKED_EXTERNAL",
        "item": "Pixhawk/基础传感器 HITL 与资产登记",
        "reason": "硬件未到货/未核验，固件和 SYS_HITL 未实际切换。",
        "unblock": "2027.03 前到货并按学校资产规定登记；刷写与 SITL 一致固件，验证 SYS_HITL=1、传感器 MQTT 与时序日志。",
        "milestone": "2027.03",
    },
    {
        "id": "EXT-RTF",
        "status": "PENDING_UBUNTU",
        "item": "S0—S5 真实 RTF、CPU/内存/GPU 与冷启动基线",
        "reason": "当前结果目录没有正式 S0—S2 summary；工具测试、smoke 或结构检查均不能替代目标环境 RTF 实测。",
        "unblock": "先跑 S0/S1/S2；S2 不达标则按预案缩至 30—50 亩并提前声明，S3 以后按需租 GPU。",
        "milestone": "阶段一遗留/2027.03",
    },
    {
        "id": "EXT-GEO-REG",
        "status": "BLOCKED_EXTERNAL",
        "item": "局部 ENU、UTM、起飞点与事件坐标配准",
        "reason": "当前结果目录没有可核验的 UTM/home/ENU/事件坐标配准证据；局部 NED→ENU 转换通过不等于真实地块配准完成。",
        "unblock": "用真实 DEM 原点、home 点和一次已知位置飞行完成配准；在配准前不要直接用事件 x/y 触发真实航线。",
        "milestone": "2027.03—2027.04",
    },
]


def interpreter_environment(python: str) -> dict[str, str]:
    """按目标解释器版本设置 PYTHONPATH，避免继承父进程的 cpXYZ 依赖。"""
    env = os.environ.copy()
    probe = subprocess.run(
        [python, "-c", "import sys; print(f'{sys.version_info.major}{sys.version_info.minor}|{sys.platform}')"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=20, check=False)
    version, separator, target_sys_platform = (probe.stdout or "").strip().partition("|")
    if probe.returncode != 0 or not separator or not version.isdigit():
        raise RuntimeError(f"无法获取 Python 版本/平台：{python}；{probe.stderr.strip()}")
    if target_sys_platform.startswith("win"):
        target_platform = "win"
    elif target_sys_platform.startswith("linux"):
        target_platform = "linux"
    elif target_sys_platform == "darwin":
        target_platform = "macos"
    else:
        target_platform = target_sys_platform.split("-")[0]
    deps = DEPS_ROOT / f"{target_platform}-cp{version}"
    # 清除父进程继承的全部受管依赖（包括父解释器自己的版本），
    # 再只加入目标解释器对应目录，避免跨平台/跨版本二进制污染。
    old_paths = [
        item for item in env.get("PYTHONPATH", "").split(os.pathsep)
        if item and not _is_managed_dep(Path(item))
    ]
    if deps.is_dir():
        old_paths.insert(0, str(deps))
    env["PYTHONPATH"] = os.pathsep.join(old_paths)
    return env


def run_unittests(python: str, labels: Sequence[str] | None = None,
                  log_path: Path | None = None) -> dict[str, Any]:
    """在子进程运行测试，避免假 GDAL 等测试模块污染验收进程。"""
    if labels:
        command = [python, "-m", "unittest", *labels, "-v"]
    else:
        command = [python, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"]
    started = time.monotonic()
    completed = subprocess.run(
        command, cwd=SOURCE_ROOT, capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False,
        env=interpreter_environment(python))
    output = (completed.stdout or "") + (completed.stderr or "")
    log_file = log_path or LOG_PATH
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log_file.write_text(
        f"$ {' '.join(command)}\n cwd={SOURCE_ROOT}\n\n{output}",
        encoding="utf-8", newline="\n")
    summary = ""
    for line in reversed(output.splitlines()):
        if line.startswith("Ran ") or line in {"OK", "FAILED"} or line.startswith("FAILED ("):
            summary = line if not summary else f"{line}; {summary}"
            if line.startswith("Ran "):
                break
    return {
        "command": command,
        "cwd": str(SOURCE_ROOT),
        "exit_code": completed.returncode,
        "passed": completed.returncode == 0,
        "duration_s": round(time.monotonic() - started, 3),
        "summary": summary,
        "log": str(log_file),
    }


def run_command(name: str, command: list[str], expected_exit_codes: tuple[int, ...] = (0,),
                output_path: Path | None = None) -> dict[str, Any]:
    completed = subprocess.run(
        command, cwd=SOURCE_ROOT, capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False,
        env=interpreter_environment(command[0]))
    output = (completed.stdout or "") + (completed.stderr or "")
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(output, encoding="utf-8", newline="\n")
    return {
        "name": name,
        "command": command,
        "exit_code": completed.returncode,
        "passed": completed.returncode in expected_exit_codes,
        "expected_exit_codes": list(expected_exit_codes),
        "output_tail": "\n".join(output.splitlines()[-12:]),
    }


def run_smoke(python: str) -> list[dict[str, Any]]:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    smoke: list[dict[str, Any]] = []

    pointcloud_report = RESULTS_DIR / "pointcloud_synthetic.json"
    result = run_command("pointcloud_synthetic", [
        python, "-m", "pointcloud.cli", "synthetic", "--rows", "4", "--cols", "4",
        "--output", str(pointcloud_report),
    ], output_path=RESULTS_DIR / "pointcloud_synthetic.log")
    if result["passed"] and pointcloud_report.is_file():
        report = json.loads(pointcloud_report.read_text(encoding="utf-8"))
        test = report.get("synthetic_test", {})
        result["passed"] = bool(test.get("passed")) and report.get("data_origin") == "SYNTHETIC_TEST"
        result["metrics"] = {
            "scope": "SYNTHETIC_TEST_ONLY",
            "f1": report.get("f1"),
            "height_relative_error_median": test.get("height_relative_error_median"),
            "warning": "不代表真实点云精度",
        }
    smoke.append(result)

    # 空图库在临时目录中审计；退出码 1 表示 DATA_NOT_READY，是预期业务状态。
    with tempfile.TemporaryDirectory(prefix="mango_gallery_empty_") as tmp:
        gallery_report = RESULTS_DIR / "gallery_gap.json"
        result = run_command("gallery_empty_gap", [
            python, "-m", "perception.gallery_audit", tmp,
            "--json-report", str(gallery_report),
        ], expected_exit_codes=(1,), output_path=RESULTS_DIR / "gallery_gap.log")
        if result["passed"] and gallery_report.is_file():
            report = json.loads(gallery_report.read_text(encoding="utf-8"))
            result["passed"] = report.get("status") == "DATA_NOT_READY"
            result["data_status"] = report.get("status")
            result["missing_images"] = {
                name: item.get("missing")
                for name, item in report.get("classes", {}).items()
                if item.get("missing", 0) > 0
            }
            result["authorization"] = report.get("authorization", {}).get("status", "MISSING")
    smoke.append(result)
    return smoke


def _latest_json(results_dir: Path, pattern: str) -> tuple[Path | None, dict[str, Any] | None]:
    candidates = sorted(
        results_dir.glob(pattern), key=lambda path: path.stat().st_mtime_ns,
        reverse=True,
    )
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            return path, data
    return None, None


def collect_runtime_evidence(results_dir: Path) -> dict[str, Any]:
    """读取本机已落盘的 SITL 证据；不把缺失或损坏文件推断为 PASS。

    这里只做证据一致性检查，不重放飞行。真实 ULog 的独立复核仍由 Task 8
    进行；报告中的状态也只表示“对应实测材料存在且关键字段一致”。
    """
    evidence: dict[str, Any] = {
        "stage1": {"status": "NOT_RECORDED", "log": "results/wsl_stage1_verify.log"},
        "dem": {"status": "NOT_RECORDED", "summary": None},
        "multi": None,
        "flight": {"status": "NOT_RUN", "summary": None},
        "air_restart": {"status": "NOT_RUN", "summary": None},
        "injector": {"status": "NOT_RUN", "summary": None},
        "benchmark": {},
        "scope": "仅读取现有结果，不代表本次离线命令重新执行了 SITL",
    }
    stage1_log = results_dir / "wsl_stage1_verify.log"
    if stage1_log.is_file():
        text = stage1_log.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"结果：PASS=(\d+)\s+FAIL=(\d+)\s+WARN=(\d+)", text)
        if match:
            passed, failed, warned = (int(value) for value in match.groups())
            evidence["stage1"] = {
                "status": "PASS" if failed == 0 and "阶段一验收通过" in text else "FAIL",
                "pass": passed, "fail": failed, "warn": warned,
                "log": "results/wsl_stage1_verify.log",
            }
    dem_dir = results_dir / "dem_candidate_26p5_101p7"
    dem_meta_path = dem_dir / "mango_terrain_meta.json"
    dem_check_path = dem_dir / "check.json"
    dem_meta: dict[str, Any] | None = None
    dem_check: dict[str, Any] | None = None
    if dem_meta_path.is_file():
        try:
            loaded = json.loads(dem_meta_path.read_text(encoding="utf-8"))
            dem_meta = loaded if isinstance(loaded, dict) else None
        except (OSError, UnicodeError, json.JSONDecodeError):
            dem_meta = None
    if dem_check_path.is_file():
        try:
            loaded = json.loads(dem_check_path.read_text(encoding="utf-8"))
            dem_check = loaded if isinstance(loaded, dict) else None
        except (OSError, UnicodeError, json.JSONDecodeError):
            dem_check = None
    if dem_meta_path.is_file() or dem_check_path.is_file():
        checks = dem_check.get("checks", []) if dem_check else []
        checks_valid = (
            isinstance(checks, list)
            and bool(checks)
            and all(isinstance(item, dict) and item.get("pass") is True
                    for item in checks)
        )
        structure_ok = dem_check is not None and dem_check.get("passed") is True and checks_valid
        candidate_ok = (
            dem_meta is not None
            and dem_meta.get("source_status") == "PUBLIC_DEM_SITE_UNCONFIRMED"
            and dem_meta.get("site_status") == "SITE_UNCONFIRMED"
            and dem_meta.get("bounds_known") is False
        )
        evidence["dem"] = {
            "status": ("PUBLIC_DEM_PIPELINE_PASS_SITE_BLOCKED"
                       if structure_ok and candidate_ok else "EVIDENCE_INCOMPLETE"),
            "summary": (str(dem_meta_path.relative_to(results_dir.parent))
                        if dem_meta_path.is_file() else None),
            "structure_check": (str(dem_check_path.relative_to(results_dir.parent))
                                if dem_check_path.is_file() else None),
            "structure_pass": structure_ok,
            "site_unconfirmed": candidate_ok,
        }

    flight_path, flight = _latest_json(
        results_dir, "sitl_runs/flight_square_*/flight_summary.json"
    )
    if flight_path and flight:
        run_dir = flight_path.parent
        node_log = run_dir / "offboard_node.log"
        ulog = run_dir / str(flight.get("ulog_file") or "flight.ulg")
        log_text = node_log.read_text(encoding="utf-8", errors="replace") if node_log.is_file() else ""
        complete = (
            str(flight.get("result", "")).startswith("PASS_")
            and "任务状态 RTL -> COMPLETE" in log_text
            and ulog.is_file() and ulog.stat().st_size > 0
        )
        evidence["flight"] = {
            "status": "PASS_SITL" if complete else "EVIDENCE_INCOMPLETE",
            "summary": str(flight_path.relative_to(results_dir.parent)),
            "run_directory": run_dir.name,
            "ulog_bytes": ulog.stat().st_size if ulog.is_file() else 0,
            "controller_complete_log": "任务状态 RTL -> COMPLETE" in log_text,
            "evidence_scope": flight.get("evidence"),
            "result": flight.get("result"),
        }

    multi_path, multi = _latest_json(
        results_dir, "multi_sitl/check_3_*/isolation_summary.json"
    )
    if multi_path and multi:
        raw_instances = multi.get("instances", {})
        instances = raw_instances if isinstance(raw_instances, dict) else {}
        passed = (
            multi.get("overall") == "PASS"
            and multi.get("readonly_bridge_pass") is True
            and len(instances) >= 3
            and all(
                isinstance(item, dict)
                and item.get("pass") is True
                and isinstance(item.get("bridge_pose_samples"), int)
                and item["bridge_pose_samples"] > 0
                for item in instances.values()
            )
            and all(
                isinstance(item, dict)
                and isinstance(item.get("status"), dict)
                and item.get("expected_sysid") == int(key) + 1
                and item["status"].get("system_id") == int(key) + 1
                and item["status"].get("failsafe") is False
                for key, item in instances.items()
                if key in {"0", "1", "2"}
            )
        )
        # 至少 0/1/2 三架都存在，避免“3 个其他键”通过上面的 all。
        passed = passed and all(key in instances for key in ("0", "1", "2"))
        evidence["multi"] = {
            "status": "PASS_ISOLATION_ONLY" if passed else "EVIDENCE_INCOMPLETE",
            "summary": str(multi_path.relative_to(results_dir.parent)),
            "instances": len(instances),
            "flight": "NOT_VERIFIED",
            "coordination": "NOT_VERIFIED",
        }

    restart_path, restart = _latest_json(
        results_dir, "sitl_runs/air_restart_*/test_result.json"
    )
    if restart_path and restart:
        run_dir = restart_path.parent
        second_log = run_dir / "second_controller.log"
        text = second_log.read_text(encoding="utf-8", errors="replace") if second_log.is_file() else ""
        passed = (
            restart.get("result") == "PASS"
            and "armed_restart_without_home" in text
            and "任务状态 RTL -> COMPLETE" in text
        )
        evidence["air_restart"] = {
            "status": "PASS_SITL" if passed else "EVIDENCE_INCOMPLETE",
            "summary": str(restart_path.relative_to(results_dir.parent)),
            "run_directory": run_dir.name,
        }

    injector_path, injector = _latest_json(
        results_dir, "sitl_runs/injector_ros_*/injector_ros_summary.json"
    )
    if injector_path and injector:
        time_section = injector.get("time")
        pose_section = injector.get("pose")
        time_ok = isinstance(time_section, dict) and time_section.get("pass") is True
        pose_ok = isinstance(pose_section, dict) and pose_section.get("pass") is True
        evidence["injector"] = {
            "status": "PASS_ROS2" if time_ok and pose_ok else "EVIDENCE_INCOMPLETE",
            "summary": str(injector_path.relative_to(results_dir.parent)),
            "time_pass": time_ok, "pose_pass": pose_ok,
        }

    for tier in ("S0", "S1", "S2"):
        # 只读正式目录顶层的 *_summary.json；smoke/ 子目录不混入正式基线。
        path, row = _latest_json(results_dir, f"sitl_benchmark/{tier}_*_summary.json")
        if not path or not row:
            continue
        status = str(row.get("status", "INVALID")).upper()
        rtf_values = [row.get("rtf_mean"), row.get("rtf_p10")]
        rtf_numbers_ok = all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0
            for value in rtf_values
        )
        samples = row.get("measured_samples")
        samples_ok = (
            isinstance(samples, int) and not isinstance(samples, bool)
            and samples >= int(row.get("min_samples") or 5)
        )
        run_completed = (
            row.get("clock_seen") is True
            and row.get("completed") is True
            and row.get("early_terminated") is False
            and row.get("simulation_interrupted") is False
        )
        valid = (
            row.get("valid") is True
            and status in {"PASS", "FAIL"}
            and rtf_numbers_ok and samples_ok and run_completed
        )
        evidence["benchmark"][tier] = {
            "status": status if valid else "INVALID",
            "valid": valid,
            "rtf_mean": row.get("rtf_mean") if valid else None,
            "rtf_p10": row.get("rtf_p10") if valid else None,
            "duration_s": row.get("duration_s"),
            "elapsed_s": row.get("elapsed_s"),
            "measured_samples": row.get("measured_samples"),
            "summary": str(path.relative_to(results_dir.parent)),
            "scope": row.get("tier_context", {}).get(
                "scope", "UNKNOWN_SCOPE_CHECK_ORIGINAL_SUMMARY"
            ),
            "arm_requests_sent_by_driver": row.get("tier_context", {}).get(
                "arm_requests_sent_by_driver"
            ),
            "arming_state_evidence": row.get("tier_context", {}).get(
                "arming_state_evidence", "NOT_RECORDED"
            ),
        }
    return evidence


def updated_external_blockers(runtime: dict[str, Any]) -> list[dict[str, Any]]:
    """返回带实测状态的副本；真实数据/硬件/多机/HITL 项不被自动解除。"""
    blockers = [dict(item) for item in EXTERNAL_BLOCKERS]
    by_id = {item["id"]: item for item in blockers}
    flight_ok = (runtime.get("flight") or {}).get("status") == "PASS_SITL"
    restart_ok = (runtime.get("air_restart") or {}).get("status") == "PASS_SITL"
    injector_ok = (runtime.get("injector") or {}).get("status") == "PASS_ROS2"

    if injector_ok:
        item = by_id["EXT-ROS-BUILD"]
        item["status"] = "PASS_SITL"
        item["item"] = "ROS 2 Jazzy colcon、px4_msgs/QoS、/clock、odom 与注入器 time/pose"
        item["reason"] = "构建、真实话题、ENU 位姿和 time/pose 注入已有本机实测证据；相机/图像桥不包含在本项结论。"
        item["evidence"] = runtime["injector"]["summary"]

    if (runtime.get("multi") or {}).get("status") == "PASS_ISOLATION_ONLY":
        item = by_id["EXT-MULTI"]
        item["status"] = "PASS_ISOLATION_ONLY"
        item["item"] = "双机/三机 SITL 命名空间、DDS 与 MAVLink 端口、只读桥接隔离"
        item["reason"] = (
            "三机 /px4_0、/px4_1、/px4_2 的 odometry/status/global position 和 "
            "inspection/uav_pose 均有实测，sysid=1/2/3，端口 14580—14582、"
            "18570—18572 独立；未验证多机起飞、航线冲突消解、编队或协同任务。"
        )
        item["evidence"] = runtime["multi"]["summary"]

    if flight_ok:
        item = by_id["EXT-SITL"]
        item["status"] = "PASS_SITL" if restart_ok else "PARTIAL_SITL"
        item["item"] = "单机 PX4 SITL 起飞、四航点、悬停、主动 RTL、落地/disarm"
        item["reason"] = (
            "完整飞行与空中控制器重启分支均有 ULog/ROS/状态机证据；"
            "不是 HITL、真机、果园航线或多机验证。"
            if restart_ok else
            "完整飞行已有证据；空中控制器重启分支尚缺一致证据，不能声称失效分支全部完成。"
        )
        item["evidence"] = runtime["flight"]["summary"]
        if restart_ok:
            item["restart_evidence"] = runtime["air_restart"]["summary"]

    bench = runtime.get("benchmark", {})
    recorded = [tier for tier in ("S0", "S1", "S2") if tier in bench]
    measured = [tier for tier in recorded if bench[tier].get("valid")]
    if recorded:
        item = by_id["EXT-RTF"]
        item["status"] = "MEASURED_S0_S2_STATIC" if len(measured) == 3 else "PARTIAL_OR_INVALID_S0_S2"
        item["item"] = "S0—S2 无头静态 SITL RTF；S3—S5、飞行/相机/风场/事件负载仍待测"
        all_static = bool(measured) and all(
            "STATIC_NO_ARM_COMMAND_HEADLESS_SITL" in str(bench[tier].get("scope", ""))
            for tier in measured
        )
        no_arm_command = bool(measured) and all(
            bench[tier].get("arm_requests_sent_by_driver") is False
            for tier in measured
        )
        if all_static and no_arm_command:
            scope_note = (
                "属于无头 server、无相机/风场/事件的静态采集；驱动未发送 Arm 请求且未安排飞行，"
                "但未直接读取 arming 状态，不能写成已核实 disarmed；不能外推全任务或 GUI 性能。"
            )
        else:
            scope_note = "各 run 的实际 scope 与解锁证据必须查 summary，不能统一称为未解锁或飞行性能。"
        item["reason"] = (
            "已有 " + "/".join(recorded) + " 的 summary；有效等级："
            + ("/".join(measured) if measured else "无") + "。" + scope_note
        )
        item["results"] = bench

    dem_evidence = runtime.get("dem") or {}
    if dem_evidence.get("status") == "PUBLIC_DEM_PIPELINE_PASS_SITE_BLOCKED":
        dem = by_id["EXT-DEM"]
        dem["status"] = "PUBLIC_DEM_PIPELINE_PASS_SITE_BLOCKED"
        dem["reason"] = (
            "公开 GLO-30 候选 DEM 的元数据与结构检查证据一致；"
            "但真实合作果园的权威边界、原点、行向、南北朝向和实测地面仍未确认。"
            "Gazebo 实际加载另见 wsl_gazebo_run_status.json 与各级 SITL 日志，"
            "本项不把结构检查写成视觉朝向或真实地面精度验收。"
        )
        dem["evidence"] = dem_evidence.get("summary")
        dem["structure_check"] = dem_evidence.get("structure_check")
    geo = by_id["EXT-GEO-REG"]
    if flight_ok:
        geo["reason"] = (
            "局部 NED→ENU 已有单机 SITL 证据；真实样地 UTM、home、行向和事件 z/xy "
            "配准仍未完成，旧事件占位原点不能直接与公开候选 DEM 混用，"
            "禁止直接用于作业航线。"
        )
    return blockers


def acceptance_evidence(runtime: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    runtime = runtime or {}
    flight_ok = (runtime.get("flight") or {}).get("status") == "PASS_SITL"
    injector_ok = (runtime.get("injector") or {}).get("status") == "PASS_ROS2"
    bench = runtime.get("benchmark", {})
    multi_ok = (runtime.get("multi") or {}).get("status") == "PASS_ISOLATION_ONLY"
    dem_ok = (
        (runtime.get("dem") or {}).get("status")
        == "PUBLIC_DEM_PIPELINE_PASS_SITE_BLOCKED"
    )
    if flight_ok and injector_ok and multi_ok:
        ac4 = "SITL_SINGLE_FLIGHT_AND_MULTI_ISOLATION_PASS_HITL_BLOCKED"
    elif flight_ok and injector_ok:
        ac4 = "SITL_SINGLE_VEHICLE_PASS_MULTI_HITL_BLOCKED"
    else:
        ac4 = "SYNTHETIC_TEST_ONLY"
    ac5 = (
        "S0_S2_STATIC_RTF_MEASURED"
        if all(tier in bench and bench[tier]["valid"] for tier in ("S0", "S1", "S2"))
        else "TOOL_TEST_PASS_RTF_PARTIAL_OR_BLOCKED"
    )
    return [
        {"ac": "AC-1", "status": "OFFLINE_PASS_IF_SUITE_PASS",
         "evidence": ["tests/test_events.py", "events/out/manifest_v1.json"]},
        {"ac": "AC-2",
         "status": ("PUBLIC_DEM_PIPELINE_PASS_REAL_SITE_BLOCKED" if dem_ok
                    else "OFFLINE_TESTS_ONLY_DEM_RUNTIME_EVIDENCE_MISSING"),
         "evidence": ["tests/test_scene.py", "tests/test_dem.py",
                      (runtime.get("dem") or {}).get("summary"),
                      (runtime.get("dem") or {}).get("structure_check")]},
        {"ac": "AC-3",
         "status": ("TARGET_ENV_PASS" if runtime.get("stage1", {}).get("status") == "PASS"
                    else "OFFLINE_PASS_IF_SUITE_PASS"),
         "evidence": ["tests/test_scene.py", "tests/test_dem.py", "scene/terrain_grid.py",
                      "results/wsl_stage1_verify.log"]},
        {"ac": "AC-4", "status": ac4,
         "evidence": ["tests/test_pointcloud.py", "results/pointcloud_synthetic.json",
                      (runtime.get("flight") or {}).get("summary"),
                      (runtime.get("injector") or {}).get("summary"),
                      (runtime.get("multi") or {}).get("summary")]},
        {"ac": "AC-5", "status": ac5,
         "evidence": ["tests/test_perception.py", "results/gallery_gap.json",
                      "results/sitl_benchmark/"]},
        {"ac": "AC-6", "status": "OFFLINE_LOGIC_PASS_RUNTIME_EVIDENCE_LINKED",
         "evidence": ["tests/test_ros2_logic.py", "ros2_ws/src/mango_bridge/"]},
        {"ac": "AC-7", "status": "THIS_REPORT",
         "evidence": ["results/midterm_offline_status.json", "results/offline_unittest.log"]},
    ]


def run_mysql_integration(python: str) -> dict[str, Any]:
    """显式运行真实 MySQL 测试；未配置时返回 BLOCKED，而不是 PASS。"""
    if os.environ.get("MANGO_TEST_MYSQL") != "1":
        return {
            "status": "BLOCKED", "passed": None, "executed": 0,
            "reason": "未设置 MANGO_TEST_MYSQL=1；离线套件中的 MySQL 用例为 skipped，"
                      "不能作为真实数据库验收证据",
        }
    result = run_unittests(
        python, ["tests.test_mysql_platform"],
        log_path=RESULTS_DIR / "mysql_integration_unittest.log",
    )
    result["status"] = "PASS" if result["passed"] else "FAIL"
    result["executed"] = True
    result["report"] = str(RESULTS_DIR / "mysql_integration_status.json")
    (RESULTS_DIR / "mysql_integration_status.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="中期前软件包离线验收")
    parser.add_argument("--python", default=sys.executable, help="用于测试的 Python 解释器")
    parser.add_argument("--skip-smoke", action="store_true", help="只跑 unittest，不生成冒烟报告")
    parser.add_argument("--test-label", action="append", default=None,
                        help="只跑指定 unittest 模块/用例，可重复；用于排查")
    parser.add_argument("--mysql-integration", action="store_true",
                        help="同时运行 tests.test_mysql_platform（需 MANGO_TEST_MYSQL=1）")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if sys.version_info < (3, 10):
        print("需要 Python 3.10+")
        return 2
    if not (SOURCE_ROOT / "tests").is_dir():
        print(f"找不到测试目录：{SOURCE_ROOT / 'tests'}")
        return 2

    missing = []
    for module in ("numpy", "scipy", "PIL", "yaml"):
        try:
            __import__(module)
        except ImportError:
            missing.append(module)
    if missing:
        print(f"缺少离线依赖：{', '.join(missing)}")
        print("请先执行：python -m pip install -r 源码/requirements-offline.txt")
        return 2

    print(f"源码根目录：{SOURCE_ROOT}")
    print(f"Python：{sys.version.split()[0]}  {sys.executable}")
    print("运行全部离线单元测试……" if not args.test_label else "运行选定的局部测试……")
    log_name = "offline_partial_unittest.log" if args.test_label else "offline_unittest.log"
    unit = run_unittests(args.python, args.test_label, log_path=RESULTS_DIR / log_name)
    print(f"  退出码 {unit['exit_code']}，耗时 {unit['duration_s']}s；{unit['summary']}")

    # 局部排查不重写正式冒烟证据；确需冒烟时写 offline_partial_* 文件。
    smoke = [] if (args.skip_smoke or args.test_label) else run_smoke(args.python)
    for item in smoke:
        print(f"  冒烟 {item['name']}：{'PASS' if item['passed'] else 'FAIL'}"
              f"（exit={item['exit_code']}）")

    mysql_integration = run_mysql_integration(args.python) if args.mysql_integration else {
        "status": "NOT_REQUESTED", "passed": None,
        "reason": "本次未加 --mysql-integration；不代表 MySQL 已验收",
    }
    if args.mysql_integration and mysql_integration["status"] == "BLOCKED":
        print("MySQL 集成测试：BLOCKED（未配置 MANGO_TEST_MYSQL=1）")
    elif args.mysql_integration:
        print(f"MySQL 集成测试：{mysql_integration['status']}；{mysql_integration.get('summary', '')}")

    partial = bool(args.test_label)
    passed = (unit["passed"] and all(item["passed"] for item in smoke)
              and mysql_integration["status"] != "FAIL")
    overall = ("PARTIAL" if passed else "FAIL") if partial else ("PASS" if passed else "FAIL")
    runtime = collect_runtime_evidence(RESULTS_DIR)
    evidence = acceptance_evidence(runtime)
    blockers = updated_external_blockers(runtime)
    if partial:
        for item in evidence:
            item["status"] = "NOT_EVALUATED_SELECTED_TESTS_ONLY"
    report = {
        "schema_version": "midterm-offline-status-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "project": "芒飞有序",
        "scope": (
            "SELECTED_TESTS_ONLY：仅用于开发排查，不代表 AC-1~AC-7 全量验收"
            if partial else
            "申报书 2026.11—2027.04 中期前软件准备；不含 2027.05 后航路网/调度算法验收"
        ),
        "partial": partial,
        "environment": {
            "python": sys.version.split()[0],
            "executable": sys.executable,
            "platform": platform.platform(),
            "cwd": str(Path.cwd()),
        },
        "overall_offline": overall,
        "unit_tests": unit,
        "smoke_tests": smoke,
        "mysql_integration": mysql_integration,
        "runtime_evidence": runtime,
        "acceptance_evidence": evidence,
        "external_blockers": blockers,
        "external_blocker_count": len(blockers),
        "completion_rate": {
            "value": None,
            "reason": "计划完成率须由项目负责人按申报书实际进度和中期认定填写；本工具不自动估算。",
        },
        "integrity_rules": [
            "OFFLINE_PASS 只表示软件离线测试通过，不代表真实数据或仿真飞行通过。",
            "SYNTHETIC_TEST 不得写成真实 DEM、真实点云或实拍识别精度。",
            "PENDING_UBUNTU 必须在 Ubuntu/Gazebo/PX4 实际执行后才能更新。",
            "BLOCKED_EXTERNAL 在输入、硬件或授权到位并完成实测前不得解除。",
        ],
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = (RESULTS_DIR / "offline_partial_status.json") if partial else STATUS_PATH
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n")

    print("\n" + "=" * 68)
    print(f"离线验收：{overall}" + ("（局部测试，未评估全部 AC）" if partial else ""))
    print(f"报告：{report_path}")
    print(f"外部/运行时待办：{len(blockers)} 项（未解除项不计为软件测试失败，也不得写成 PASS）")
    for blocker in blockers:
        print(f"  [{blocker['status']}] {blocker['item']}")
    print("=" * 68)
    # 局部排查即使测试通过也不能作为正式 AC 验收；返回码 0 仅表示所选测试通过。
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
