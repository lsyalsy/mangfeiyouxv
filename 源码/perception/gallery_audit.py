#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实拍图库与 YOLO 标注审计。

扫描目录中的 .jpg/.jpeg/.png 图片及 YOLO 检测标签，按类别统计实例数和
覆盖图片数，检查图片/标签配对、非法标签、重复图片、train/val/test 跨集合
SHA-256 泄漏以及实拍授权文件，并输出机器可读的缺口报告。

注意：本模块只审计用户提供的文件，不下载、不生成图片，也不判断图片是否
真的来自实拍。报告中的 READY_FOR_TRAINING 仅表示文件层面的检查通过。

用法（在 源码/ 目录）：
    python -m perception.gallery_audit /path/to/gallery
    python -m perception.gallery_audit /path/to/gallery --json-report audit.json
    python -m perception.gallery_audit /path/to/gallery --names PEST,DISEASE,GROWTH,FOREIGN,FIRE,OOD,DECOY
    python -m perception.gallery_audit /path/to/gallery --target PEST=500 --target DISEASE=500

退出码：0=READY_FOR_TRAINING，1=DATA_NOT_READY，2=参数或输入路径错误。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterable

DEFAULT_NAMES = (
    "PEST",
    "DISEASE",
    "GROWTH",
    "FOREIGN",
    "FIRE",
    "OOD",
    "DECOY",
)

# 项目记忆中的图库数量区间下限；单位为“含该类别的图片数”。
DEFAULT_TARGETS: dict[str, int] = {
    "PEST": 500,
    "DISEASE": 500,
    "GROWTH": 300,
    "FOREIGN": 200,
    "FIRE": 100,
    "OOD": 300,
    "DECOY": 0,
}

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
DEFAULT_SPLITS = ("train", "val", "test")
SPLIT_ALIASES = {
    "train": "train",
    "val": "val",
    "valid": "val",
    "validation": "val",
    "test": "test",
}
AUTHORIZATION_NAMES = ("AUTHORIZATION.txt", "license.json")
NON_LABEL_FILENAMES = {"classes.txt"}
SCHEMA_VERSION = "1.0"


class GalleryAuditError(ValueError):
    """图库路径、名称配置或目标配置不合法。"""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalize_names(names: Any = None) -> dict[int, str]:
    """把名称配置规范化为 ``{class_id: class_name}``。

    支持：
    - 序列：``["PEST", "DISEASE"]``，下标即类别 ID；
    - ID→名称：``{"0": "PEST", "1": "DISEASE"}``；
    - 名称→ID：``{"PEST": 0, "DISEASE": 1}``；
    - 逗号分隔字符串：``"PEST,DISEASE"``。
    """
    if names is None:
        return {index: name for index, name in enumerate(DEFAULT_NAMES)}

    if isinstance(names, str):
        raw_names: Any = [part.strip() for part in names.split(",") if part.strip()]
    else:
        raw_names = names

    if isinstance(raw_names, dict):
        items = list(raw_names.items())
        if not items:
            raise GalleryAuditError("names 不能为空")

        numeric_keys = all(
            _parse_class_id_key(key) is not None for key, _ in items
        )
        numeric_values = all(
            _parse_class_id_key(value) is not None for _, value in items
        )
        result: dict[int, str] = {}
        if numeric_keys:
            for key, value in items:
                class_id = _parse_class_id_key(key)
                assert class_id is not None
                if not isinstance(value, str) or not value.strip():
                    raise GalleryAuditError(f"类别 {key} 的名称为空或不是字符串")
                result[class_id] = value.strip()
        elif numeric_values:
            for key, value in items:
                class_id = _parse_class_id_key(value)
                assert class_id is not None
                if not isinstance(key, str) or not key.strip():
                    raise GalleryAuditError(f"类别 ID {value} 的名称为空")
                result[class_id] = key.strip()
        else:
            raise GalleryAuditError(
                "names 映射必须是 {类别ID: 名称} 或 {名称: 类别ID}"
            )
    elif isinstance(raw_names, (list, tuple)):
        if not raw_names:
            raise GalleryAuditError("names 不能为空")
        result = {}
        for index, value in enumerate(raw_names):
            if not isinstance(value, str) or not value.strip():
                raise GalleryAuditError(f"第 {index} 个类别名称非法：{value!r}")
            result[index] = value.strip()
    else:
        raise GalleryAuditError("names 必须是字符串、序列或映射")

    if any(class_id < 0 for class_id in result):
        raise GalleryAuditError("类别 ID 不能为负数")
    if len(set(result.values())) != len(result):
        raise GalleryAuditError("names 中存在重复类别名称")
    if len(set(result)) != len(result):
        raise GalleryAuditError("names 中存在重复类别 ID")
    return dict(sorted(result.items()))


def _parse_class_id_key(value: Any) -> int | None:
    if _is_int(value):
        return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def parse_targets(
    targets: Any,
    class_names_by_id: dict[int, str],
) -> dict[str, int]:
    """合并默认目标；``targets`` 只覆盖显式给出的类别。"""
    name_to_id = {name: class_id for class_id, name in class_names_by_id.items()}
    folded_name_to_id = {name.casefold(): class_id for class_id, name in class_names_by_id.items()}
    merged: dict[str, int] = {}
    for name in class_names_by_id.values():
        merged[name] = int(DEFAULT_TARGETS.get(name.strip().upper(), 0))

    if targets is None:
        return merged
    if not isinstance(targets, dict):
        raise GalleryAuditError("targets 必须是 {类别名: 数量} 映射")

    for key, value in targets.items():
        if isinstance(key, int) or (isinstance(key, str) and key.strip().isdigit()):
            class_id = _parse_class_id_key(key)
            if class_id not in class_names_by_id:
                raise GalleryAuditError(f"targets 引用了未配置的类别 ID：{key}")
            name = class_names_by_id[class_id]
        else:
            name = str(key).strip()
            if name not in name_to_id:
                folded_id = folded_name_to_id.get(name.casefold())
                if folded_id is None:
                    raise GalleryAuditError(f"targets 引用了未配置的类别：{name}")
                name = class_names_by_id[folded_id]
        if not _is_int(value) or value < 0:
            raise GalleryAuditError(f"目标数量必须是非负整数：{name}={value!r}")
        merged[name] = value
    return merged


def _relative_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _split_for_path(relative: Path, split_names: Iterable[str]) -> str:
    aliases = {name.casefold(): name for name in split_names}
    allowed_canonical = {
        SPLIT_ALIASES.get(name, name) for name in aliases
    }
    for part in relative.parts[:-1]:
        folded = part.casefold()
        canonical = SPLIT_ALIASES.get(folded, folded)
        if canonical in allowed_canonical:
            return canonical
        if folded in aliases:
            return aliases[folded]
    return "unspecified"


def _pair_keys(relative: Path, kind: str) -> set[tuple[str, ...]]:
    """生成图片与标签可互相匹配的键。

    同时支持 ``images/train/a.jpg`` + ``labels/train/a.txt``、
    ``train/images/a.jpg`` + ``train/labels/a.txt``、以及同目录配对。
    """
    stem_parts = list(relative.with_suffix("").parts)
    original = tuple(part.casefold() for part in stem_parts)
    keys = {original}
    for index, part in enumerate(stem_parts):
        if part.casefold() == kind:
            reduced = stem_parts[:index] + stem_parts[index + 1:]
            keys.add(tuple(component.casefold() for component in reduced))
    return keys


def _find_authorization(
    root: Path,
    authorization: str | Path | None,
) -> tuple[Path | None, list[str]]:
    if authorization is not None:
        candidate = Path(authorization)
        if not candidate.is_absolute():
            candidate = root / candidate
        return candidate, [candidate.as_posix()]

    searched: list[Path] = [root / name for name in AUTHORIZATION_NAMES]
    case_insensitive: dict[str, Path] = {}
    # 兼容大小写不同的授权文件名，但仍只在图库根目录查找。
    try:
        for child in sorted(root.iterdir()):
            if child.is_file():
                case_insensitive.setdefault(child.name.casefold(), child)
    except OSError:
        pass

    for candidate in searched:
        actual = candidate
        if not actual.is_file():
            actual = case_insensitive.get(candidate.name.casefold(), candidate)
        if actual.is_file() and actual.stat().st_size > 0:
            return actual, [path.as_posix() for path in searched]

    # 若只有空授权文件，返回它以便报告 EMPTY，而不是笼统地说 MISSING。
    for candidate in searched:
        actual = candidate
        if not actual.is_file():
            actual = case_insensitive.get(candidate.name.casefold(), candidate)
        if actual.is_file():
            return actual, [path.as_posix() for path in searched]
    return None, [path.as_posix() for path in searched]


def _parse_yolo_label(
    path: Path,
    class_names: dict[int, str],
) -> tuple[list[int], list[dict[str, Any]], list[dict[str, Any]]]:
    """返回有效类别 ID 列表、语法错误和未知类别记录。"""
    class_ids: list[int] = []
    errors: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []

    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        errors.append({"line": None, "message": f"标签读取失败：{exc}"})
        return class_ids, errors, unknown

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        if len(fields) != 5:
            errors.append({
                "line": line_number,
                "message": f"YOLO 检测行应有 5 个字段，实际 {len(fields)} 个",
            })
            continue

        try:
            class_id = int(fields[0])
            if fields[0].strip() != str(class_id) and fields[0].strip() != f"+{class_id}":
                raise ValueError("类别 ID 必须是整数")
            x_center, y_center, width, height = (float(value) for value in fields[1:])
        except ValueError as exc:
            errors.append({
                "line": line_number,
                "message": f"类别或坐标无法解析：{exc}",
            })
            continue

        coordinates = (x_center, y_center, width, height)
        if not all(math.isfinite(value) for value in coordinates):
            errors.append({"line": line_number, "message": "坐标必须是有限数值"})
            continue
        if not (0.0 <= x_center <= 1.0 and 0.0 <= y_center <= 1.0):
            errors.append({
                "line": line_number,
                "message": "中心点 x/y 必须位于 [0, 1]（YOLO 归一化坐标）",
            })
            continue
        if not (0.0 < width <= 1.0 and 0.0 < height <= 1.0):
            errors.append({
                "line": line_number,
                "message": "框宽高必须位于 (0, 1]",
            })
            continue

        if class_id not in class_names:
            unknown.append({
                "line": line_number,
                "class_id": class_id,
                "message": f"类别 ID {class_id} 不在 names 配置中",
            })
            errors.append({
                "line": line_number,
                "message": f"未知类别 ID：{class_id}",
            })
            continue
        class_ids.append(class_id)

    return class_ids, errors, unknown


def audit_gallery(
    root: str | Path,
    *,
    names: Any = None,
    targets: dict[str, int] | None = None,
    authorization: str | Path | None = None,
    require_authorization: bool = True,
    split_names: Iterable[str] = DEFAULT_SPLITS,
) -> dict[str, Any]:
    """审计图库并返回可直接 JSON 序列化的报告。

    参数：
        root: 图库根目录，递归扫描。
        names: YOLO 类别配置，格式见 :func:`normalize_names`。
        targets: 按类别名覆盖最低图片数；未给出的类别沿用默认下限。
        authorization: 自定义授权文件；相对路径按 root 解析。
        require_authorization: 授权缺失是否阻止 READY；默认 True。
        split_names: 需要识别的数据集合目录名。

    异常：
        GalleryAuditError: root 不是已存在目录，或 names/targets 非法。
    """
    root_path = Path(root).resolve()
    if not root_path.exists():
        raise GalleryAuditError(f"图库目录不存在：{root_path}")
    if not root_path.is_dir():
        raise GalleryAuditError(f"图库路径不是目录：{root_path}")

    class_names = normalize_names(names)
    required_by_name = parse_targets(targets, class_names)
    splits = tuple(split_names)
    if not splits:
        raise GalleryAuditError("split_names 不能为空")

    auth_path, auth_searched = _find_authorization(root_path, authorization)
    auth_present = bool(auth_path and auth_path.is_file() and auth_path.stat().st_size > 0)
    auth_valid = auth_present
    auth_issue: str | None = None
    if auth_path is None:
        auth_issue = "MISSING"
    elif not auth_path.is_file():
        auth_issue = "MISSING"
    elif auth_path.stat().st_size == 0:
        auth_issue = "EMPTY"
        auth_present = False
        auth_valid = False
    elif auth_path.suffix.casefold() == ".json":
        try:
            license_data = json.loads(auth_path.read_text(encoding="utf-8-sig"))
            if not isinstance(license_data, (dict, list)):
                raise ValueError("license.json 顶层应为对象或数组")
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
            auth_valid = False
            auth_issue = f"INVALID_JSON: {exc}"

    excluded_labels: set[Path] = set()
    if auth_path is not None:
        try:
            excluded_labels.add(auth_path.resolve())
        except OSError:
            excluded_labels.add(auth_path.absolute())

    image_paths = sorted(
        path for path in root_path.rglob("*")
        if path.is_file() and path.suffix.casefold() in IMAGE_SUFFIXES
    )
    label_paths = sorted(
        path for path in root_path.rglob("*")
        if path.is_file()
        and path.suffix.casefold() == ".txt"
        and path.name.casefold() not in NON_LABEL_FILENAMES
        and path.resolve() not in excluded_labels
    )

    label_records: dict[Path, dict[str, Any]] = {}
    labels_by_key: dict[tuple[str, ...], list[Path]] = {}
    invalid_labels: list[dict[str, Any]] = []
    unknown_class_rows: list[dict[str, Any]] = []

    for label_path in label_paths:
        relative = _relative_path(label_path, root_path)
        class_ids, errors, unknown = _parse_yolo_label(label_path, class_names)
        record = {
            "path": label_path,
            "relative": relative,
            "class_ids": class_ids,
            "errors": errors,
            "unknown": unknown,
            "keys": _pair_keys(Path(relative), "labels"),
        }
        label_records[label_path] = record
        for key in record["keys"]:
            labels_by_key.setdefault(key, []).append(label_path)
        if errors:
            invalid_labels.append({
                "file": relative,
                "errors": errors,
            })
        for item in unknown:
            unknown_class_rows.append({"file": relative, **item})

    used_labels: set[Path] = set()
    image_records: list[dict[str, Any]] = []
    images_without_labels: list[str] = []
    hash_errors: list[dict[str, str]] = []
    hash_groups: dict[str, list[dict[str, Any]]] = {}
    split_counts: dict[str, int] = {}
    instances_by_name = {name: 0 for name in class_names.values()}
    images_by_name = {name: 0 for name in class_names.values()}

    # 实例数按标签文件计一次，避免同一标签被 jpg/png 共用时重复累计。
    for record in label_records.values():
        for class_id in record["class_ids"]:
            instances_by_name[class_names[class_id]] += 1

    for image_path in image_paths:
        relative_path = Path(_relative_path(image_path, root_path))
        relative = relative_path.as_posix()
        split = _split_for_path(relative_path, splits)
        split_counts[split] = split_counts.get(split, 0) + 1

        matched: dict[Path, None] = {}
        for key in _pair_keys(relative_path, "images"):
            for label_path in labels_by_key.get(key, []):
                matched[label_path] = None
        matched_labels = sorted(matched)
        used_labels.update(matched_labels)

        image_class_ids: set[int] = set()
        for label_path in matched_labels:
            image_class_ids.update(label_records[label_path]["class_ids"])
        for class_id in image_class_ids:
            images_by_name[class_names[class_id]] += 1

        if not matched_labels:
            images_without_labels.append(relative)

        digest: str | None = None
        try:
            digest = _sha256(image_path)
            hash_groups.setdefault(digest, []).append({
                "path": relative,
                "split": split,
            })
        except OSError as exc:
            hash_errors.append({"file": relative, "error": f"读取失败：{exc}"})

        image_records.append({
            "path": relative,
            "sha256": digest,
            "split": split,
            "labels": [label_records[path]["relative"] for path in matched_labels],
            "classes": sorted(class_names[class_id] for class_id in image_class_ids),
        })

    orphan_labels = sorted(
        record["relative"]
        for path, record in label_records.items()
        if path not in used_labels
    )

    duplicate_groups: list[dict[str, Any]] = []
    cross_split_leaks: list[dict[str, Any]] = []
    for digest, entries in sorted(hash_groups.items()):
        if len(entries) < 2:
            continue
        group_splits = sorted({entry["split"] for entry in entries})
        known_splits = sorted(
            split for split in group_splits if split in {"train", "val", "test"}
        )
        group = {
            "sha256": digest,
            "files": [entry["path"] for entry in entries],
            "splits": group_splits,
            "cross_split": len(set(known_splits)) > 1,
        }
        duplicate_groups.append(group)
        if group["cross_split"]:
            cross_split_leaks.append(group)

    classes_report: dict[str, dict[str, Any]] = {}
    gaps: dict[str, int] = {}
    instance_gaps: dict[str, int] = {}
    gap_details: list[dict[str, Any]] = []
    for class_id, name in class_names.items():
        target = required_by_name[name]
        image_count = images_by_name[name]
        instance_count = instances_by_name[name]
        missing = max(0, target - image_count)
        instance_missing = max(0, target - instance_count)
        satisfied = image_count >= target
        classes_report[name] = {
            "class_id": class_id,
            "instances": instance_count,
            "images": image_count,
            "target": target,
            "required_images": target,
            "missing": missing,
            "instance_gap": instance_missing,
            "satisfied": satisfied,
            "target_unit": "images",
        }
        gaps[name] = missing
        instance_gaps[name] = instance_missing
        if missing > 0:
            gap_details.append({
                "category": name,
                "current_images": image_count,
                "target_images": target,
                "missing_images": missing,
                "current_instances": instance_count,
            })

    authorization_check = (not require_authorization) or auth_valid
    checks = {
        "gallery_nonempty": len(image_paths) > 0,
        "class_targets_met": all(
            classes_report[name]["satisfied"] for name in classes_report
        ),
        "authorization_present": authorization_check,
        "all_images_have_label_files": not images_without_labels,
        "no_orphan_labels": not orphan_labels,
        "labels_valid": not invalid_labels,
        "no_duplicate_images": not duplicate_groups,
        "no_cross_split_leaks": not cross_split_leaks,
        "all_images_hashed": not hash_errors,
    }
    ready = all(checks.values())

    issues: list[str] = []
    messages: list[str] = []
    if not image_paths:
        issues.append("GALLERY_EMPTY")
        messages.append("图库没有发现 jpg/jpeg/png 图片")
    if not checks["class_targets_met"]:
        issues.append("CLASS_GAP")
        messages.append("一个或多个类别未达到最低图片数量")
    if require_authorization and not auth_valid:
        issues.append("AUTHORIZATION_MISSING")
        messages.append(f"授权文件缺失或无效：{auth_issue or 'MISSING'}")
    if images_without_labels:
        issues.append("IMAGES_WITHOUT_LABELS")
        messages.append(f"{len(images_without_labels)} 张图片没有同名/对应标签文件")
    if orphan_labels:
        issues.append("ORPHAN_LABELS")
        messages.append(f"{len(orphan_labels)} 个标签找不到对应图片")
    if invalid_labels:
        issues.append("INVALID_LABELS")
        messages.append(f"{len(invalid_labels)} 个标签文件存在非法行或未知类别")
    if duplicate_groups:
        issues.append("DUPLICATE_IMAGES")
        messages.append(f"{len(duplicate_groups)} 组图片具有相同 SHA-256")
    if cross_split_leaks:
        issues.append("CROSS_SPLIT_LEAKS")
        messages.append(f"{len(cross_split_leaks)} 组重复图片跨越 train/val/test")
    if hash_errors:
        issues.append("HASH_ERRORS")
        messages.append(f"{len(hash_errors)} 张图片无法读取和计算哈希")

    total_instances = sum(instances_by_name.values())
    images_with_label_files = len(image_paths) - len(images_without_labels)
    annotated_images = sum(1 for record in image_records if record["classes"])
    background_images = images_with_label_files - annotated_images

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "audit_type": "GALLERY_AND_YOLO_LABELS",
        "root": str(root_path),
        "status": "READY_FOR_TRAINING" if ready else "DATA_NOT_READY",
        "ready": ready,
        "ready_for_training": ready,
        "target_basis": "images_per_class",
        "summary": {
            "image_count": len(image_paths),
            "label_file_count": len(label_paths),
            "images_with_label_files": images_with_label_files,
            "annotated_images": annotated_images,
            "background_images": background_images,
            "images_without_labels": len(images_without_labels),
            "orphan_label_count": len(orphan_labels),
            "invalid_label_file_count": len(invalid_labels),
            "unknown_class_row_count": len(unknown_class_rows),
            "instance_count": total_instances,
            "duplicate_group_count": len(duplicate_groups),
            "cross_split_leak_group_count": len(cross_split_leaks),
            "hash_error_count": len(hash_errors),
            "split_counts": dict(sorted(split_counts.items())),
        },
        "classes": classes_report,
        "per_class": classes_report,
        # 常用扁平别名：gaps[类别] = 还差多少张该类图片。
        "gaps": gaps,
        "target_gaps": gaps,
        "image_gaps": gaps,
        "instance_gaps": instance_gaps,
        "gap_details": gap_details,
        "instances_by_class": dict(instances_by_name),
        "images_by_class": dict(images_by_name),
        "instance_counts": dict(instances_by_name),
        "image_counts": dict(images_by_name),
        "current_image_counts": dict(images_by_name),
        "targets": dict(required_by_name),
        "required_counts": dict(required_by_name),
        # category_counts 按 YOLO 标注实例数计；图片覆盖数见 image_counts。
        "category_counts": dict(instances_by_name),
        "required_images_by_class": dict(required_by_name),
        "authorization": {
            "required": require_authorization,
            "present": auth_present,
            "missing": not auth_present,
            "valid": auth_valid,
            "checked_scope": "presence_and_json_syntax_only",
            "content_verified": False,
            "manual_verification_required": True,
            "path": str(auth_path) if auth_path is not None else None,
            "searched": auth_searched,
            "issue": auth_issue,
        },
        "checks": checks,
        "issues": issues,
        "messages": messages,
        "images_without_labels": images_without_labels,
        "unpaired_images": images_without_labels,
        "orphan_labels": orphan_labels,
        "orphan_label_files": orphan_labels,
        "invalid_labels": invalid_labels,
        "unknown_class_rows": unknown_class_rows,
        "duplicates": duplicate_groups,
        "duplicate_groups": duplicate_groups,
        "cross_split_leaks": cross_split_leaks,
        "hash_errors": hash_errors,
        "image_files": image_records,
        "note": "READY 仅表示文件数量、配对、授权与哈希检查通过，不代表模型指标达标。",
    }
    return report


def load_names_file(path: str | Path) -> Any:
    """读取 JSON names 配置；非 JSON 文本按每行一个类别名读取。"""
    names_path = Path(path)
    try:
        text = names_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise GalleryAuditError(f"无法读取 names 文件：{names_path}: {exc}") from exc
    if names_path.suffix.casefold() == ".json":
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise GalleryAuditError(f"names JSON 解析失败：{exc}") from exc
    return [line.strip() for line in text.splitlines() if line.strip()]


def parse_target_values(values: Iterable[str] | None) -> dict[str, int]:
    """解析一个或多个 ``NAME=N`` / ``ID=N`` 命令行目标值。"""
    result: dict[str, int] = {}
    if not values:
        return result
    for raw_value in values:
        for item in raw_value.split(","):
            item = item.strip()
            if not item:
                continue
            name, separator, raw_number = item.partition("=")
            if not separator or not name.strip():
                raise GalleryAuditError(f"目标格式应为 NAME=N：{item!r}")
            try:
                number = int(raw_number.strip())
            except ValueError as exc:
                raise GalleryAuditError(f"目标数量不是整数：{item!r}") from exc
            if number < 0:
                raise GalleryAuditError(f"目标数量不能为负：{item!r}")
            result[name.strip()] = number
    return result


def _write_json(report: dict[str, Any], destination: str | Path) -> None:
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if str(destination) == "-":
        sys.stdout.write(text)
        return
    output_path = Path(destination)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(text, encoding="utf-8", newline="\n")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="审计实拍图库、YOLO 标签、授权、重复图片和跨集合泄漏"
    )
    parser.add_argument("root", type=Path, help="图库根目录（递归扫描）")
    parser.add_argument(
        "--names",
        default=None,
        help="逗号分隔的类别名，顺序对应 YOLO class id",
    )
    parser.add_argument(
        "--names-file",
        type=Path,
        default=None,
        help="JSON names（列表或映射）或每行一个类别名的文本",
    )
    parser.add_argument(
        "--target",
        action="append",
        default=None,
        metavar="NAME=N",
        help="覆盖某类别最低图片数，可重复或使用逗号分隔",
    )
    parser.add_argument(
        "--authorization",
        default=None,
        help="自定义授权文件；相对路径按图库根目录解析",
    )
    parser.add_argument(
        "--authorization-optional",
        action="store_true",
        help="仅用于软件测试：授权缺失不阻止 READY（报告仍会标记缺失）",
    )
    parser.add_argument(
        "--json-report",
        type=Path,
        default=None,
        help="将完整 JSON 报告写入文件；使用 - 输出到 stdout",
    )
    parser.add_argument("--json", action="store_true", help="将完整 JSON 输出到 stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.names and args.names_file:
        parser.error("--names 与 --names-file 不能同时使用")

    try:
        names = load_names_file(args.names_file) if args.names_file else args.names
        targets = parse_target_values(args.target)
        report = audit_gallery(
            args.root,
            names=names,
            targets=targets,
            authorization=args.authorization,
            require_authorization=not args.authorization_optional,
        )
    except GalleryAuditError as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"文件读取失败：{exc}", file=sys.stderr)
        return 2

    if args.json or str(args.json_report) == "-":
        _write_json(report, "-")
    if args.json_report is not None and str(args.json_report) != "-":
        try:
            _write_json(report, args.json_report)
        except OSError as exc:
            print(f"报告写入失败：{exc}", file=sys.stderr)
            return 2

    if not args.json and str(args.json_report) != "-":
        summary = report["summary"]
        print(f"状态：{report['status']}")
        print(
            f"图片 {summary['image_count']}，标签 {summary['label_file_count']}，"
            f"实例 {summary['instance_count']}；"
            f"无标签图片 {summary['images_without_labels']}，"
            f"孤立标签 {summary['orphan_label_count']}，"
            f"重复组 {summary['duplicate_group_count']}，"
            f"跨集合泄漏组 {summary['cross_split_leak_group_count']}"
        )
        if report["gaps"]:
            gap_text = ", ".join(
                f"{name}={missing}" for name, missing in report["gaps"].items()
            )
            print(f"各类缺口（图片数）：{gap_text}")
        print(
            "授权文件："
            + ("已提供/可读取，内容仍需人工核验"
               if report["authorization"]["valid"] else "缺失或无效")
        )
        for message in report["messages"]:
            print(f"- {message}")
        if args.json_report is not None:
            print(f"JSON 报告：{args.json_report}")

    return 0 if report["status"] == "READY_FOR_TRAINING" else 1


if __name__ == "__main__":
    raise SystemExit(main())
