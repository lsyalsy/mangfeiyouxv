#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验“芒飞有序”统一实验格式的任务配置与结果集。

只依赖 Python 3.9+ 标准库，不需要 jsonschema 等第三方包。

用法（仓库根目录）：
    python3 源码/experiments/validate_experiment.py \
        源码/experiments/examples/sample_task.json \
        源码/experiments/examples/sample_result

    # 只校验任务配置
    python3 源码/experiments/validate_experiment.py --task-only \
        源码/experiments/examples/sample_task.json

    # 输出机器可读报告
    python3 源码/experiments/validate_experiment.py TASK_JSON RESULT_DIR \
        --json-report /tmp/validation_report.json

退出码：
    0  校验通过
    1  存在校验错误
    2  参数、路径或读取错误
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA_DIR = Path(__file__).resolve().parent / "schema"
REQUIRED_TASK_FIELDS = (
    "task_id",
    "task_type",
    "scene_version",
    "tree_count",
    "uav_count",
    "algorithm",
    "random_seed",
    "execution_mode",
)
REQUIRED_RESULT_FILES = (
    "metrics.json",
    "trajectories.json",
    "events.json",
    "experiment.log",
)
SCHEMA_FILES = {
    "task": "task.schema.json",
    "manifest": "manifest.schema.json",
    "metrics": "metrics.schema.json",
    "trajectories": "trajectories.schema.json",
    "events": "events.schema.json",
    "checkpoint": "checkpoint.schema.json",
}
STD_METRIC_CODES = {"COV", "DEP", "SEP", "DLY", "TIM"}


# ---------------------------------------------------------------------------
# 最小 JSON Schema 校验器（覆盖本项目 schema 用到的关键字）
# ---------------------------------------------------------------------------

def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return _is_number(value)
    return True


def _json_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _json_equal(a, b) for a, b in zip(left, right)
        )
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _json_equal(left[k], right[k]) for k in left
        )
    return left == right


def _check_format(value: str, fmt: str) -> bool:
    if fmt == "date-time":
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return False
    return True


def _validate_schema(instance: Any, schema: dict, path: str = "$") -> list[str]:
    """返回错误消息列表；只实现本项目 schema 用到的 JSON Schema 子集。"""
    errors: list[str] = []
    if not isinstance(schema, dict):
        return errors

    if "type" in schema:
        allowed = schema["type"]
        allowed_list = allowed if isinstance(allowed, list) else [allowed]
        if not any(_type_matches(instance, item) for item in allowed_list):
            errors.append(
                f"{path}: 类型应为 {'/'.join(allowed_list)}，实际为 "
                f"{type(instance).__name__}"
            )
            return errors

    if "const" in schema and not _json_equal(instance, schema["const"]):
        errors.append(f"{path}: 必须等于 {schema['const']!r}，实际为 {instance!r}")

    if "enum" in schema and not any(
        _json_equal(instance, item) for item in schema["enum"]
    ):
        errors.append(f"{path}: 不在允许取值 {schema['enum']!r} 中")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: 字符串长度应 ≥ {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: 字符串长度应 ≤ {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: 不匹配模式 {schema['pattern']!r}")
        if "format" in schema and not _check_format(instance, schema["format"]):
            errors.append(f"{path}: 不符合 {schema['format']} 格式")

    if _is_number(instance):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: 应 ≥ {schema['minimum']}，实际为 {instance}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: 应 ≤ {schema['maximum']}，实际为 {instance}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            errors.append(f"{path}: 应 > {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and instance >= schema["exclusiveMaximum"]:
            errors.append(f"{path}: 应 < {schema['exclusiveMaximum']}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: 数组长度应 ≥ {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: 数组长度应 ≤ {schema['maxItems']}")
        if schema.get("uniqueItems"):
            seen: set[str] = set()
            for item in instance:
                key = json.dumps(item, ensure_ascii=False, sort_keys=True)
                if key in seen:
                    errors.append(f"{path}: 数组元素必须唯一，发现重复项")
                    break
                seen.add(key)
        items = schema.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(instance):
                errors.extend(_validate_schema(item, items, f"{path}[{index}]"))
        elif isinstance(items, list):
            for index, (item, sub_schema) in enumerate(zip(instance, items)):
                errors.extend(_validate_schema(item, sub_schema, f"{path}[{index}]"))

    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: 缺少必填字段 {key!r}")
        properties = schema.get("properties", {}) or {}
        for key, sub_schema in properties.items():
            if key in instance:
                errors.extend(
                    _validate_schema(instance[key], sub_schema, f"{path}.{key}")
                )
        additional = schema.get("additionalProperties", True)
        extra_keys = [key for key in instance if key not in properties]
        if additional is False:
            for key in extra_keys:
                errors.append(f"{path}: 不允许的额外字段 {key!r}")
        elif isinstance(additional, dict):
            for key in extra_keys:
                errors.extend(
                    _validate_schema(instance[key], additional, f"{path}.{key}")
                )

    if "allOf" in schema:
        for sub_schema in schema["allOf"]:
            errors.extend(_validate_schema(instance, sub_schema, path))

    if "anyOf" in schema:
        if not any(
            not _validate_schema(instance, sub_schema, path)
            for sub_schema in schema["anyOf"]
        ):
            errors.append(f"{path}: 不满足 anyOf 任一分支")

    if "oneOf" in schema:
        matches = sum(
            1
            for sub_schema in schema["oneOf"]
            if not _validate_schema(instance, sub_schema, path)
        )
        if matches != 1:
            errors.append(f"{path}: 应恰好满足 oneOf 的 1 个分支，实际 {matches} 个")

    if "not" in schema and not _validate_schema(instance, schema["not"], path):
        errors.append(f"{path}: 命中了 not 禁止的 schema")

    if "if" in schema:
        condition_ok = not _validate_schema(instance, schema["if"], path)
        branch = schema.get("then") if condition_ok else schema.get("else")
        if isinstance(branch, dict):
            errors.extend(_validate_schema(instance, branch, path))

    return errors


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative_path(raw: Any) -> bool:
    if not isinstance(raw, str) or not raw:
        return False
    if "\\" in raw or raw.startswith("/"):
        return False
    parts = raw.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def _load_json(path: Path, label: str, errors: list[str]) -> Any:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        errors.append(f"{label}: 文件不存在 {path}")
        return None
    except (OSError, UnicodeDecodeError) as exc:
        errors.append(f"{label}: 无法读取 {path}（{exc}）")
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        errors.append(f"{label}: JSON 解析失败（{exc}）")
        return None


def load_schemas(schema_dir: Path | None = None) -> dict[str, dict]:
    directory = schema_dir or SCHEMA_DIR
    schemas: dict[str, dict] = {}
    for name, filename in SCHEMA_FILES.items():
        path = directory / filename
        schemas[name] = json.loads(path.read_text(encoding="utf-8"))
    return schemas


def _check_file_entries(
    entries: Any,
    base_dir: Path,
    label: str,
    errors: list[str],
) -> dict[str, dict]:
    """校验 {path, bytes, sha256} 列表，返回 path -> entry。"""
    result: dict[str, dict] = {}
    if not isinstance(entries, list):
        return result
    base = base_dir.resolve()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        rel = entry.get("path")
        if not _safe_relative_path(rel):
            errors.append(f"{label}[{index}]: 非法相对路径 {rel!r}")
            continue
        if rel in result:
            errors.append(f"{label}: 重复登记文件 {rel}")
            continue
        result[rel] = entry
        target = (base_dir / rel).resolve()
        if not target.is_relative_to(base):
            errors.append(f"{label}: 路径越界 {rel}")
            continue
        if not target.is_file():
            errors.append(f"{label}: 登记文件不存在 {rel}")
            continue
        actual_bytes = target.stat().st_size
        if isinstance(entry.get("bytes"), int) and entry["bytes"] != actual_bytes:
            errors.append(
                f"{label}: {rel} 字节数不一致（登记 {entry['bytes']}，实际 {actual_bytes}）"
            )
        actual_sha = _sha256_file(target)
        if entry.get("sha256") != actual_sha:
            errors.append(f"{label}: {rel} SHA-256 不一致")
    return result


def _collect_relative_files(root: Path) -> set[str]:
    found: set[str] = set()
    for path in root.rglob("*"):
        if path.is_file():
            found.add(path.relative_to(root).as_posix())
    return found


def _check_checkpoint(
    result_dir: Path,
    schemas: dict[str, dict],
    errors: list[str],
    warnings: list[str],
) -> set[str]:
    """校验可选 checkpoint 目录，返回其中的相对路径集合。"""
    ckpt_dir = result_dir / "checkpoint"
    root_ckpt = result_dir / "checkpoint.json"
    if root_ckpt.exists():
        warnings.append("发现顶层 checkpoint.json；标准格式使用 checkpoint/ 目录")
    if not ckpt_dir.exists():
        return set()
    if not ckpt_dir.is_dir():
        errors.append("checkpoint: 已存在但不是目录")
        return set()
    meta_path = ckpt_dir / "checkpoint.json"
    if not meta_path.is_file():
        errors.append("checkpoint: 目录存在但缺少 checkpoint/checkpoint.json")
        return set()
    meta = _load_json(meta_path, "checkpoint/checkpoint.json", errors)
    if meta is None:
        return {"checkpoint/checkpoint.json"}
    for message in _validate_schema(meta, schemas["checkpoint"], "$"):
        errors.append(f"checkpoint.schema: {message}")
    entries = _check_file_entries(
        meta.get("files", []), ckpt_dir, "checkpoint.files", errors
    )
    listed = {"checkpoint/checkpoint.json"} | {
        f"checkpoint/{rel}" for rel in entries
    }
    actual = _collect_relative_files(ckpt_dir)
    actual_full = {f"checkpoint/{rel}" for rel in actual}
    for missing in sorted(actual_full - listed):
        warnings.append(f"checkpoint: 未在 checkpoint.json files 中登记 {missing}")
    for absent in sorted(listed - actual_full):
        if absent != "checkpoint/checkpoint.json":
            errors.append(f"checkpoint: 登记文件不存在 {absent}")
    return listed


# ---------------------------------------------------------------------------
# 主校验函数
# ---------------------------------------------------------------------------

def validate_experiment(
    task_path: str | Path,
    result_dir: str | Path | None = None,
    *,
    task_only: bool = False,
    schema_dir: str | Path | None = None,
) -> dict[str, Any]:
    """校验任务配置与（可选）结果集，返回机器可读报告。"""
    task_path = Path(task_path)
    errors: list[str] = []
    warnings: list[str] = []
    report: dict[str, Any] = {
        "ok": False,
        "task_path": str(task_path),
        "result_dir": str(result_dir) if result_dir is not None else None,
        "errors": errors,
        "warnings": warnings,
        "summary": {},
    }
    schemas = load_schemas(Path(schema_dir) if schema_dir else None)

    if not task_path.is_file():
        errors.append(f"task: 文件不存在 {task_path}")
        return report

    task = _load_json(task_path, "task", errors)
    if task is None:
        return report
    for message in _validate_schema(task, schemas["task"], "$"):
        errors.append(f"task.schema: {message}")

    if task_only or result_dir is None:
        if result_dir is None and not task_only:
            errors.append("未提供结果目录（如只校验任务请显式加 --task-only）")
        report["summary"]["task_id"] = task.get("task_id") if isinstance(task, dict) else None
        report["ok"] = not errors
        return report

    result_root = Path(result_dir)
    if not result_root.is_dir():
        errors.append(f"result: 结果目录不存在 {result_root}")
        return report

    # 必需文件
    for filename in REQUIRED_RESULT_FILES:
        if not (result_root / filename).is_file():
            errors.append(f"result: 缺少必需文件 {filename}")

    manifest = _load_json(result_root / "manifest.json", "manifest", errors) \
        if (result_root / "manifest.json").is_file() else None

    metrics = _load_json(result_root / "metrics.json", "metrics", errors) \
        if (result_root / "metrics.json").is_file() else None
    trajectories = _load_json(
        result_root / "trajectories.json", "trajectories", errors
    ) if (result_root / "trajectories.json").is_file() else None
    events = _load_json(result_root / "events.json", "events", errors) \
        if (result_root / "events.json").is_file() else None

    schema_map = (
        ("manifest", manifest),
        ("metrics", metrics),
        ("trajectories", trajectories),
        ("events", events),
    )
    for name, data in schema_map:
        if data is not None:
            for message in _validate_schema(data, schemas[name], "$"):
                errors.append(f"{name}.schema: {message}")

    # 日志
    log_path = result_root / "experiment.log"
    if log_path.is_file():
        try:
            log_text = log_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"experiment.log: 无法按 UTF-8 读取（{exc}）")
        else:
            if not log_text.strip():
                errors.append("experiment.log: 日志为空")

    # 跨文件一致性
    task_id = task.get("task_id") if isinstance(task, dict) else None
    task_mode = task.get("execution_mode") if isinstance(task, dict) else None
    run_id = manifest.get("run_id") if isinstance(manifest, dict) else None

    if isinstance(manifest, dict) and task_id is not None:
        if manifest.get("task_id") != task_id:
            errors.append(
                f"manifest: task_id={manifest.get('task_id')!r} 与 task.json 的 {task_id!r} 不一致"
            )
        if manifest.get("execution_mode") != task_mode:
            errors.append(
                f"manifest: execution_mode={manifest.get('execution_mode')!r} 与 task.json 的 {task_mode!r} 不一致"
            )
        if "task_type" in manifest and manifest.get("task_type") != task.get("task_type"):
            errors.append("manifest: task_type 与 task.json 不一致")

    for name, data in (("metrics", metrics), ("trajectories", trajectories), ("events", events)):
        if not isinstance(data, dict):
            continue
        if task_id is not None and data.get("task_id") != task_id:
            errors.append(f"{name}: task_id 与 task.json 不一致")
        if run_id is not None and data.get("run_id") != run_id:
            errors.append(f"{name}: run_id 与 manifest 不一致")

    if isinstance(metrics, dict) and isinstance(metrics.get("metrics"), list):
        codes = [
            item.get("code")
            for item in metrics["metrics"]
            if isinstance(item, dict)
        ]
        duplicates = sorted({code for code in codes if code and codes.count(code) > 1})
        if duplicates:
            errors.append(f"metrics: 指标代码重复 {duplicates}")

    # 历史回放标注
    if task_mode == "historical_replay" or (
        isinstance(manifest, dict) and manifest.get("execution_mode") == "historical_replay"
    ):
        if not isinstance(manifest, dict):
            pass
        else:
            if manifest.get("is_historical_replay") is not True:
                errors.append("historical_replay: is_historical_replay 必须为 true")
            label = manifest.get("display_label") or ""
            if "历史回放" not in label:
                errors.append("historical_replay: display_label 必须包含“历史回放”")
            notice = manifest.get("replay_notice") or ""
            if "非实时" not in notice or "只读" not in notice:
                errors.append("historical_replay: replay_notice 必须同时包含“非实时”和“只读”")
            if not manifest.get("replay_source"):
                errors.append("historical_replay: 必须提供 replay_source")
    elif isinstance(manifest, dict) and manifest.get("is_historical_replay") is not False:
        errors.append("manifest: 非 historical_replay 模式 is_historical_replay 必须为 false")

    # manifest.files 清单与哈希
    manifest_files: dict[str, dict] = {}
    if isinstance(manifest, dict) and isinstance(manifest.get("files"), list):
        manifest_files = _check_file_entries(
            manifest["files"], result_root, "manifest.files", errors
        )
        for required in REQUIRED_RESULT_FILES:
            if required not in manifest_files:
                errors.append(f"manifest.files: 未登记必需结果文件 {required}")
        if isinstance(manifest.get("result_summary"), dict):
            summary = manifest["result_summary"]
            expected = {
                "metrics_count": len(metrics.get("metrics", []))
                if isinstance(metrics, dict) and isinstance(metrics.get("metrics"), list)
                else None,
                "trajectory_count": len(trajectories.get("trajectories", []))
                if isinstance(trajectories, dict)
                and isinstance(trajectories.get("trajectories"), list)
                else None,
                "event_count": len(events.get("events", []))
                if isinstance(events, dict) and isinstance(events.get("events"), list)
                else None,
            }
            for key, actual in expected.items():
                if actual is not None and summary.get(key) != actual:
                    errors.append(
                        f"manifest.result_summary.{key}={summary.get(key)!r} 与实际 {actual} 不一致"
                    )

    checkpoint_files = _check_checkpoint(result_root, schemas, errors, warnings)
    for rel in sorted(checkpoint_files):
        if isinstance(manifest, dict) and isinstance(manifest.get("files"), list) \
                and rel not in manifest_files:
            errors.append(f"manifest.files: 未登记 checkpoint 文件 {rel}")

    # 未登记的额外文件仅提示
    if isinstance(manifest, dict) and isinstance(manifest.get("files"), list):
        actual_files = _collect_relative_files(result_root)
        allowed_untracked = {"manifest.json", "validation_report.json"}
        untracked = sorted(actual_files - set(manifest_files) - allowed_untracked)
        if untracked:
            warnings.append(f"result: 以下文件未在 manifest.files 中登记：{untracked}")

    report["summary"] = {
        "task_id": task_id,
        "run_id": run_id,
        "execution_mode": manifest.get("execution_mode") if isinstance(manifest, dict) else None,
        "is_historical_replay": manifest.get("is_historical_replay") if isinstance(manifest, dict) else None,
        "metrics_count": len(metrics.get("metrics", []))
        if isinstance(metrics, dict) and isinstance(metrics.get("metrics"), list)
        else 0,
        "trajectory_count": len(trajectories.get("trajectories", []))
        if isinstance(trajectories, dict)
        and isinstance(trajectories.get("trajectories"), list)
        else 0,
        "event_count": len(events.get("events", []))
        if isinstance(events, dict) and isinstance(events.get("events"), list)
        else 0,
        "checkpoint_present": (result_root / "checkpoint").is_dir(),
        "files_checked": len(manifest_files),
    }
    report["ok"] = not errors
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="校验“芒飞有序”统一实验格式的任务配置与结果集"
    )
    parser.add_argument("task", help="task.json 路径")
    parser.add_argument("result", nargs="?", default=None, help="结果目录路径")
    parser.add_argument(
        "--task-only",
        action="store_true",
        help="只校验任务配置，不校验结果目录",
    )
    parser.add_argument(
        "--json-report",
        default=None,
        help="可选：将校验报告写入该 JSON 文件",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.task_only and args.result is None:
        parser.error("必须提供结果目录，或显式使用 --task-only 只校验任务配置")

    task_path = Path(args.task)
    if not task_path.is_file():
        print(f"ERROR: task.json 不存在：{task_path}", file=sys.stderr)
        return 2
    if args.result is not None and not args.task_only and not Path(args.result).is_dir():
        print(f"ERROR: 结果目录不存在：{args.result}", file=sys.stderr)
        return 2

    report = validate_experiment(
        task_path,
        None if args.task_only else args.result,
        task_only=args.task_only,
    )
    if args.json_report:
        report_path = Path(args.json_report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    status = "PASS" if report["ok"] else "FAIL"
    print(f"[{status}] 统一实验格式校验")
    print(f"  task: {report['task_path']}")
    if report.get("result_dir"):
        print(f"  result: {report['result_dir']}")
    if report["summary"]:
        print("  summary: " + json.dumps(report["summary"], ensure_ascii=False))
    for warning in report["warnings"]:
        print(f"  WARN: {warning}")
    for error in report["errors"]:
        print(f"  ERROR: {error}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
