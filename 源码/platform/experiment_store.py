#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一实验结果的校验、归档、列表与详情读取。

只读写 ``源码/results/experiments/<task_id>/<run_id>/`` 只读证据目录；
校验逻辑复用 ``源码/experiments/validate_experiment.py``，不复制规则。
导入失败（校验不通过或实验包不合法）不会写入任何归档文件。
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import shutil
import sys
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

PLATFORM_DIR = Path(__file__).resolve().parent
SOURCE_DIR = PLATFORM_DIR.parent
EXPERIMENTS_DIR = SOURCE_DIR / "results" / "experiments"
VALIDATOR_PATH = SOURCE_DIR / "experiments" / "validate_experiment.py"

MAX_ZIP_BYTES = 64 * 1024 * 1024
MAX_EXTRACTED_BYTES = 256 * 1024 * 1024
MAX_ZIP_ENTRIES = 2000
MAX_LOG_CHARS = 200_000

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,95}$")
REQUIRED_RESULT_FILES = (
    "manifest.json",
    "metrics.json",
    "trajectories.json",
    "events.json",
    "experiment.log",
)
STANDARD_METRIC_CODES = {"COV", "DEP", "SEP", "DLY", "TIM"}

MODE_DISPLAY_LABELS = {
    "realtime_simulation": "实时仿真（归档只读）",
    "historical_replay": "历史回放（非实时/只读）",
    "offline_experiment": "离线实验（非实时）",
}

_VALIDATOR = None


class ExperimentImportError(RuntimeError):
    """实验包不合法或校验失败；``report`` 为校验器返回的机器可读报告。"""

    def __init__(
        self,
        message: str,
        *,
        errors: list[str] | None = None,
        report: dict[str, Any] | None = None,
        status: int = 400,
    ) -> None:
        super().__init__(message)
        self.errors = list(errors or [])
        self.report = report
        self.status = status


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _validator():
    global _VALIDATOR
    if _VALIDATOR is None:
        spec = importlib.util.spec_from_file_location(
            "mango_validate_experiment_store", VALIDATOR_PATH
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        _VALIDATOR = module
    return _VALIDATOR


def _archive_root(archive_root: str | Path | None = None) -> Path:
    return Path(archive_root) if archive_root is not None else Path(EXPERIMENTS_DIR)


def public_archive_dir(archive_root: str | Path | None = None) -> str:
    root = _archive_root(archive_root)
    try:
        return root.resolve().relative_to(SOURCE_DIR.parent.resolve()).as_posix()
    except ValueError:
        return str(root)


def _safe_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SAFE_ID_RE.match(value):
        raise ValueError(f"{label} 不合法：{value!r}")
    return value


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json_file(
    path: Path, errors: list[str], label: str, *, required: bool = True
) -> Any:
    if not path.is_file():
        if required:
            errors.append(f"缺少文件 {label}")
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(f"{label} 无法读取或解析：{exc}")
        return None


def mode_display_label(execution_mode: Any) -> str:
    return MODE_DISPLAY_LABELS.get(
        str(execution_mode or ""), str(execution_mode or "未知模式")
    )


def locate_package(root: Path) -> tuple[Path, Path]:
    """定位实验包中的 task.json 与结果目录；支持扁平与 result/ 子目录两种布局。"""
    root = root.resolve()
    if not root.is_dir():
        raise ExperimentImportError(f"实验包路径不存在或不是目录：{root}")
    candidates = (
        (root / "task.json", root),
        (root / "task.json", root / "result"),
        (root / "task" / "task.json", root / "result"),
        (root / "result" / "task.json", root / "result"),
    )
    for task_path, result_dir in candidates:
        if task_path.is_file() and result_dir.is_dir():
            return task_path, result_dir
    if (root / "task.json").is_file():
        return root / "task.json", root
    if (root / "result" / "task.json").is_file():
        return root / "result" / "task.json", root / "result"
    raise ExperimentImportError(
        "实验包缺少 task.json；请将 task.json 与 manifest.json 等结果文件放在同一目录，"
        "或使用 task.json + result/ 布局"
    )


def _ensure_no_symlinks(root: Path, label: str) -> None:
    for path in root.rglob("*"):
        if path.is_symlink():
            rel = path.relative_to(root).as_posix()
            raise ExperimentImportError(f"{label} 不允许符号链接：{rel}")


def _copy_result_tree(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.rglob("*")):
        rel = path.relative_to(source)
        if any(part in {"", ".", ".."} for part in rel.parts):
            raise ExperimentImportError(f"结果目录包含非法路径：{rel.as_posix()}")
        if path.is_symlink():
            raise ExperimentImportError(f"结果目录不允许符号链接：{rel.as_posix()}")
        target = destination / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def _validate_package(task_path: Path, result_dir: Path) -> dict[str, Any]:
    report = _validator().validate_experiment(str(task_path), str(result_dir))
    if not report.get("ok"):
        errors = list(report.get("errors") or ["校验器未返回具体原因"])
        raise ExperimentImportError(
            f"实验校验失败（{len(errors)} 项）：{errors[0]}",
            errors=errors,
            report=report,
        )
    return report


def import_from_paths(
    task_path: str | Path,
    result_dir: str | Path,
    *,
    archive_root: str | Path | None = None,
    imported_by: str | None = None,
    source_type: str = "server_directory",
    source_ref: str | None = None,
) -> dict[str, Any]:
    """校验 task.json + 结果目录后落盘归档；校验失败不落盘。"""
    task_path = Path(task_path)
    result_dir = Path(result_dir)
    if not task_path.is_file():
        raise ExperimentImportError(f"task.json 不存在：{task_path}")
    if not result_dir.is_dir():
        raise ExperimentImportError(f"结果目录不存在：{result_dir}")
    task_path = task_path.resolve()
    result_dir = result_dir.resolve()
    _ensure_no_symlinks(result_dir, "结果目录")
    if task_path.is_symlink():
        raise ExperimentImportError("task.json 不允许符号链接")

    report = _validate_package(task_path, result_dir)

    task = json.loads(task_path.read_text(encoding="utf-8"))
    manifest_path = result_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    task_id = _safe_id(task.get("task_id") or manifest.get("task_id"), "task_id")
    run_id = _safe_id(manifest.get("run_id"), "run_id")
    if task.get("task_id") != manifest.get("task_id"):
        raise ExperimentImportError("task_id 与 manifest 不一致")

    root = _archive_root(archive_root).resolve()
    task_dir = root / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".import-", dir=str(task_dir)))
    try:
        _copy_result_tree(result_dir, staging)
        shutil.copy2(task_path, staging / "task.json")
        (staging / "validation_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        import_meta = {
            "imported_at": _now_iso(),
            "imported_by": imported_by,
            "source_type": source_type,
            "source_ref": source_ref,
            "package_manifest_sha256": _sha256_file(manifest_path),
            "validation_ok": True,
        }
        (staging / "import_meta.json").write_text(
            json.dumps(import_meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        run_dir = task_dir / run_id
        replaced = run_dir.exists()
        backup = None
        if replaced:
            backup = task_dir / f".old-{run_id}-{uuid.uuid4().hex[:8]}"
            run_dir.rename(backup)
        try:
            staging.rename(run_dir)
        except OSError:
            if backup is not None and not run_dir.exists():
                backup.rename(run_dir)
            raise
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    summary = get_experiment(task_id, run_id, archive_root=root)
    return {"experiment": summary, "validation": report, "replaced": replaced}


def _display_source_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(SOURCE_DIR.parent.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def import_from_directory(
    source_path: str | Path,
    *,
    archive_root: str | Path | None = None,
    imported_by: str | None = None,
    source_type: str = "server_directory",
    source_ref: str | None = None,
) -> dict[str, Any]:
    """从服务器上的实验包目录导入；目录需含 task.json 与结果文件（或 result/）。"""
    root = Path(source_path)
    if not str(source_path).strip():
        raise ExperimentImportError("实验包目录不能为空")
    task_path, result_dir = locate_package(root)
    ref = source_ref or _display_source_path(root)
    return import_from_paths(
        task_path,
        result_dir,
        archive_root=archive_root,
        imported_by=imported_by,
        source_type=source_type,
        source_ref=ref,
    )


def _find_zip_root(extracted: Path) -> Path:
    if (extracted / "task.json").is_file() or (extracted / "manifest.json").is_file():
        return extracted
    if (extracted / "result").is_dir() or (extracted / "task").is_dir():
        return extracted
    children = [
        child for child in extracted.iterdir()
        if child.is_dir() and child.name != "__MACOSX"
    ]
    if len(children) == 1:
        child = children[0]
        if (
            (child / "task.json").is_file()
            or (child / "manifest.json").is_file()
            or (child / "result").is_dir()
        ):
            return child
    return extracted


def import_zip_bytes(
    data: bytes,
    filename: str = "experiment.zip",
    *,
    archive_root: str | Path | None = None,
    imported_by: str | None = None,
) -> dict[str, Any]:
    """安全解压并导入 zip 实验包；拒绝路径穿越、符号链接与超限压缩包。"""
    if not data:
        raise ExperimentImportError("上传的压缩包为空")
    if len(data) > MAX_ZIP_BYTES:
        raise ExperimentImportError(
            f"压缩包超过 {MAX_ZIP_BYTES // (1024 * 1024)} MB 限制"
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExperimentImportError(f"不是有效的 ZIP 压缩包：{exc}") from exc
    temp_dir = Path(tempfile.mkdtemp(prefix="mango-experiment-zip-"))
    try:
        with archive:
            infos = archive.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ExperimentImportError(
                    f"压缩包文件数超过 {MAX_ZIP_ENTRIES} 个限制"
                )
            total = 0
            for info in infos:
                name = info.filename
                if not name:
                    continue
                if "\\" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                    raise ExperimentImportError(f"压缩包包含非法路径：{name!r}")
                parts = PurePosixPath(name).parts
                if any(part in {"", ".", ".."} for part in parts):
                    raise ExperimentImportError(f"压缩包包含越界路径：{name!r}")
                mode = info.external_attr >> 16
                if mode and (mode & 0o170000) == 0o120000:
                    raise ExperimentImportError(f"压缩包不允许符号链接：{name}")
                total += info.file_size
                if total > MAX_EXTRACTED_BYTES:
                    raise ExperimentImportError(
                        f"压缩包解压后超过 {MAX_EXTRACTED_BYTES // (1024 * 1024)} MB 限制"
                    )
            archive.extractall(temp_dir)
        package_root = _find_zip_root(temp_dir)
        return import_from_directory(
            package_root,
            archive_root=archive_root,
            imported_by=imported_by,
            source_type="zip_upload",
            source_ref=Path(filename or "experiment.zip").name,
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _load_summary(
    task_dir_name: str, run_dir: Path, archive_root: str | Path | None = None
) -> dict[str, Any]:
    errors: list[str] = []
    manifest = _read_json_file(run_dir / "manifest.json", errors, "manifest.json")
    task = _read_json_file(run_dir / "task.json", errors, "task.json", required=False)
    metrics_doc = _read_json_file(run_dir / "metrics.json", errors, "metrics.json")
    trajectories_doc = _read_json_file(
        run_dir / "trajectories.json", errors, "trajectories.json"
    )
    events_doc = _read_json_file(run_dir / "events.json", errors, "events.json")
    report = _read_json_file(
        run_dir / "validation_report.json", errors, "validation_report.json",
        required=False,
    )
    meta = _read_json_file(
        run_dir / "import_meta.json", errors, "import_meta.json", required=False
    )

    manifest = manifest if isinstance(manifest, dict) else {}
    task = task if isinstance(task, dict) else {}
    metrics_doc = metrics_doc if isinstance(metrics_doc, dict) else {}
    trajectories_doc = trajectories_doc if isinstance(trajectories_doc, dict) else {}
    events_doc = events_doc if isinstance(events_doc, dict) else {}
    report = report if isinstance(report, dict) else {}
    meta = meta if isinstance(meta, dict) else {}

    metrics = metrics_doc.get("metrics")
    metrics = metrics if isinstance(metrics, list) else []
    trajectories = trajectories_doc.get("trajectories")
    trajectories = trajectories if isinstance(trajectories, list) else []
    events = events_doc.get("events")
    events = events if isinstance(events, list) else []

    validation_errors = list(report.get("errors") or [])
    if errors:
        validation_errors = errors + validation_errors
    validation_warnings = list(report.get("warnings") or [])
    validation_ok = bool(report.get("ok")) and not errors
    if report and not report.get("ok"):
        validation_ok = False

    execution_mode = manifest.get("execution_mode") or task.get("execution_mode")
    task_id = task.get("task_id") or manifest.get("task_id") or task_dir_name
    run_id = manifest.get("run_id") or run_dir.name

    return {
        "task_id": task_id,
        "run_id": run_id,
        "display_label": manifest.get("display_label") or "未命名实验",
        "execution_mode": execution_mode,
        "mode_display_label": mode_display_label(execution_mode),
        "is_historical_replay": bool(manifest.get("is_historical_replay")),
        "replay_notice": manifest.get("replay_notice"),
        "replay_source": manifest.get("replay_source"),
        "status": manifest.get("status"),
        "created_at": manifest.get("created_at"),
        "data_scope": manifest.get("data_scope"),
        "task_type": task.get("task_type") or manifest.get("task_type"),
        "algorithm": task.get("algorithm"),
        "random_seed": task.get("random_seed"),
        "scene_version": task.get("scene_version"),
        "uav_count": task.get("uav_count"),
        "tree_count": task.get("tree_count"),
        "parameters": task.get("parameters") if isinstance(task.get("parameters"), dict) else {},
        "task_notes": task.get("notes"),
        "manifest_notes": manifest.get("notes"),
        "environment": manifest.get("environment") if isinstance(manifest.get("environment"), dict) else {},
        "metrics": metrics,
        "metrics_count": len(metrics),
        "trajectory_count": len(trajectories),
        "event_count": len(events),
        "has_trajectories": len(trajectories) > 0,
        "checkpoint_present": (run_dir / "checkpoint").is_dir(),
        "files": manifest.get("files") if isinstance(manifest.get("files"), list) else [],
        "validation": {
            "ok": validation_ok,
            "errors": validation_errors,
            "warnings": validation_warnings,
            "files_checked": report.get("summary", {}).get("files_checked")
            if isinstance(report.get("summary"), dict) else None,
        },
        "source": {
            "type": meta.get("source_type") or "archive",
            "ref": meta.get("source_ref"),
            "imported_at": meta.get("imported_at"),
            "imported_by": meta.get("imported_by"),
            "package_manifest_sha256": meta.get("package_manifest_sha256"),
        },
        "archive_path": public_archive_dir(archive_root) + f"/{task_dir_name}/{run_dir.name}",
        "log_available": (run_dir / "experiment.log").is_file(),
    }


def list_experiments(archive_root: str | Path | None = None) -> list[dict[str, Any]]:
    """扫描归档目录，返回按导入/记录时间倒序的实验摘要列表。"""
    root = _archive_root(archive_root)
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for task_dir in sorted(root.iterdir()):
        if not task_dir.is_dir() or task_dir.name.startswith("."):
            continue
        for run_dir in sorted(task_dir.iterdir()):
            if not run_dir.is_dir() or run_dir.name.startswith("."):
                continue
            if not (run_dir / "manifest.json").is_file():
                continue
            try:
                items.append(_load_summary(task_dir.name, run_dir, root))
            except Exception as exc:  # 损坏归档也要列出原因，不让列表整页失败
                items.append({
                    "task_id": task_dir.name,
                    "run_id": run_dir.name,
                    "display_label": "归档读取失败",
                    "execution_mode": None,
                    "mode_display_label": "未知模式",
                    "is_historical_replay": False,
                    "validation": {"ok": False, "errors": [f"归档读取失败：{exc}"], "warnings": []},
                    "source": {"type": "archive", "ref": None, "imported_at": None},
                    "metrics": [],
                    "metrics_count": 0,
                    "trajectory_count": 0,
                    "event_count": 0,
                    "archive_path": public_archive_dir(root) + f"/{task_dir.name}/{run_dir.name}",
                })
    items.sort(
        key=lambda item: (
            item.get("source", {}).get("imported_at")
            or item.get("created_at")
            or "",
            item.get("task_id") or "",
            item.get("run_id") or "",
        ),
        reverse=True,
    )
    return items


def _run_dir(task_id: str, run_id: str, archive_root: str | Path | None) -> Path:
    task_id = _safe_id(task_id, "task_id")
    run_id = _safe_id(run_id, "run_id")
    root = _archive_root(archive_root).resolve()
    run_dir = (root / task_id / run_id).resolve()
    if run_dir.parent.parent != root:
        raise ValueError("实验路径越界")
    if not (run_dir / "manifest.json").is_file():
        raise FileNotFoundError(f"实验不存在：{task_id}/{run_id}")
    return run_dir


def get_experiment(
    task_id: str, run_id: str, archive_root: str | Path | None = None
) -> dict[str, Any]:
    """返回实验详情：任务参数、指标、轨迹、事件、日志、校验报告与来源。"""
    run_dir = _run_dir(task_id, run_id, archive_root)
    summary = _load_summary(task_id, run_dir, archive_root)
    errors: list[str] = []
    detail = dict(summary)
    detail["task"] = _read_json_file(
        run_dir / "task.json", errors, "task.json", required=False
    ) or {}
    detail["manifest"] = _read_json_file(run_dir / "manifest.json", errors, "manifest.json") or {}
    detail["metrics_document"] = _read_json_file(
        run_dir / "metrics.json", errors, "metrics.json"
    ) or {}
    detail["trajectories"] = _read_json_file(
        run_dir / "trajectories.json", errors, "trajectories.json"
    ) or {}
    detail["events_document"] = _read_json_file(
        run_dir / "events.json", errors, "events.json"
    ) or {}
    detail["validation_report"] = _read_json_file(
        run_dir / "validation_report.json", errors, "validation_report.json",
        required=False,
    ) or {}
    detail["import_meta"] = _read_json_file(
        run_dir / "import_meta.json", errors, "import_meta.json", required=False
    ) or {}
    log_path = run_dir / "experiment.log"
    log_text = None
    if log_path.is_file():
        try:
            log_text = log_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"experiment.log 无法读取：{exc}")
        else:
            if len(log_text) > MAX_LOG_CHARS:
                log_text = log_text[:MAX_LOG_CHARS] + "\n…（日志过长，已截断，可下载原文件）"
    detail["log"] = log_text
    if errors:
        validation = dict(detail["validation"])
        validation["ok"] = False
        validation["errors"] = list(validation.get("errors") or []) + errors
        detail["validation"] = validation
    return detail


def resolve_experiment_file(
    task_id: str, run_id: str, relative_path: str,
    archive_root: str | Path | None = None,
) -> Path:
    run_dir = _run_dir(task_id, run_id, archive_root)
    if not relative_path or "\\" in relative_path or relative_path.startswith("/"):
        raise ValueError("非法文件路径")
    parts = PurePosixPath(relative_path).parts
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("非法文件路径")
    target = (run_dir / relative_path).resolve()
    if not target.is_relative_to(run_dir):
        raise ValueError("文件路径越界")
    if not target.is_file():
        raise FileNotFoundError(f"实验文件不存在：{relative_path}")
    return target
