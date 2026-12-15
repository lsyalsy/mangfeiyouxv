#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单木检测的匈牙利匹配与误差统计。

匹配只使用平面 XY 距离，距离超过门限的预测/真值不会被强行配对。
合成数据的阈值通过仅表示 ``SYNTHETIC_TEST`` 回归通过，绝不代表真实
果园 F1、树高或冠幅精度。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from scipy.optimize import linear_sum_assignment

from .io import PointCloudError, hash_points
from .synthetic import SYNTHETIC_TEST


class EvaluationError(ValueError):
    """真值、预测或匹配参数不合法。"""


def _tree_field(tree: dict[str, Any], *names: str, required: bool = True) -> Any:
    for name in names:
        if name in tree and tree[name] is not None:
            return tree[name]
    if required:
        raise EvaluationError(f"树记录缺少字段，候选名：{names}")
    return None


def _finite_number(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise EvaluationError(f"{label} 不是数值：{value!r}") from exc
    if not math.isfinite(number):
        raise EvaluationError(f"{label} 含 NaN/Inf：{value!r}")
    return number


def normalize_tree_record(tree: Any, index: int, role: str) -> dict[str, Any]:
    """统一 Schema 字段和算法短字段，并校验坐标/树高。"""

    if not isinstance(tree, dict):
        raise EvaluationError(f"{role}[{index}] 必须是对象/dict，实际 {type(tree).__name__}")
    x = _finite_number(_tree_field(tree, "x"), f"{role}[{index}].x")
    y = _finite_number(_tree_field(tree, "y"), f"{role}[{index}].y")
    height = _finite_number(
        _tree_field(tree, "height_m", "height"), f"{role}[{index}].height"
    )
    if height <= 0:
        raise EvaluationError(f"{role}[{index}].height 必须为正数，实际 {height!r}")
    crown_value = _tree_field(
        tree, "crown_diam_m", "crown_diam", required=False
    )
    crown = None if crown_value is None else _finite_number(
        crown_value, f"{role}[{index}].crown_diam"
    )
    if crown is not None and crown < 0:
        raise EvaluationError(
            f"{role}[{index}].crown_diam 不能为负，实际 {crown!r}"
        )
    volume_value = _tree_field(
        tree, "crown_volume_m3", "crown_volume", required=False
    )
    volume = None if volume_value is None else _finite_number(
        volume_value, f"{role}[{index}].crown_volume"
    )
    tree_id = _tree_field(tree, "tree_id", "id", required=False)
    if tree_id is None:
        tree_id = f"{role[:1].upper()}{index + 1:04d}"

    return {
        "index": index,
        "tree_id": str(tree_id),
        "x": x,
        "y": y,
        "height": height,
        "crown_diam": crown,
        "crown_volume": volume,
        "raw": tree,
    }


def _coerce_predictions(predictions: Any) -> list[dict[str, Any]]:
    if isinstance(predictions, dict):
        if "trees" not in predictions:
            raise EvaluationError("预测报告缺少 trees 列表")
        predictions = predictions["trees"]
    if predictions is None:
        return []
    if not isinstance(predictions, (list, tuple)):
        raise EvaluationError("predictions 必须是树记录列表或含 trees 的报告 dict")
    return list(predictions)


def _relative_error(predicted: float, truth: float) -> float | None:
    if abs(truth) < 1e-12:
        return None
    return abs(predicted - truth) / abs(truth)


def _error_summary(
    errors: list[dict[str, float | None]], prefix: str
) -> dict[str, Any]:
    absolute = [
        item[f"{prefix}_abs_error"]
        for item in errors
        if item.get(f"{prefix}_abs_error") is not None
    ]
    relative = [
        item[f"{prefix}_relative_error"]
        for item in errors
        if item.get(f"{prefix}_relative_error") is not None
    ]
    signed = [
        item[f"{prefix}_error"]
        for item in errors
        if item.get(f"{prefix}_error") is not None
    ]
    if not absolute:
        return {
            "count": 0,
            "median_abs_error": None,
            "median_relative_error": None,
            "median_relative_error_percent": None,
            "median_signed_error": None,
            "mean_abs_error": None,
            "max_abs_error": None,
            "rmse": None,
        }

    abs_arr = np.asarray(absolute, dtype=np.float64)
    rel_arr = np.asarray(relative, dtype=np.float64)
    signed_arr = np.asarray(signed, dtype=np.float64)
    return {
        "count": int(len(abs_arr)),
        "median_abs_error": float(np.median(abs_arr)),
        "median_relative_error": float(np.median(rel_arr)) if rel_arr.size else None,
        "median_relative_error_percent": (
            float(100.0 * np.median(rel_arr)) if rel_arr.size else None
        ),
        "median_signed_error": float(np.median(signed_arr)),
        "mean_abs_error": float(np.mean(abs_arr)),
        "max_abs_error": float(np.max(abs_arr)),
        "rmse": float(np.sqrt(np.mean(abs_arr**2))),
    }


def evaluate_matches(
    predictions: Any,
    ground_truth: Sequence[dict[str, Any]],
    *,
    match_distance_m: float = 2.0,
    input_sha256: str | None = None,
    data_origin: str = SYNTHETIC_TEST,
    f1_threshold: float = 0.90,
    height_relative_error_threshold: float = 0.10,
) -> dict[str, Any]:
    """匈牙利分配 + 距离门限匹配，输出计数、误差分布和逐株明细。

    ``height_relative_error_threshold=0.10`` 表示 10%。误差中位数只在
    成功匹配的 TP 上统计；FP/FN 不参与参数误差中位数。
    """

    if not np.isfinite(match_distance_m) or match_distance_m <= 0:
        raise EvaluationError("match_distance_m 必须是有限正数")
    if not ground_truth:
        raise EvaluationError("ground_truth 为空，无法计算召回率/F1")
    if not isinstance(ground_truth, (list, tuple)):
        raise EvaluationError("ground_truth 必须是逐株真值列表")

    pred_raw = _coerce_predictions(predictions)
    pred = [
        normalize_tree_record(tree, index, "pred")
        for index, tree in enumerate(pred_raw)
    ]
    truth = [
        normalize_tree_record(tree, index, "truth")
        for index, tree in enumerate(ground_truth)
    ]

    n_pred, n_truth = len(pred), len(truth)
    distances = np.full((n_pred, n_truth), np.inf, dtype=np.float64)
    for i, p in enumerate(pred):
        for j, t in enumerate(truth):
            distances[i, j] = math.hypot(p["x"] - t["x"], p["y"] - t["y"])

    matched_pairs: list[tuple[int, int, float]] = []
    if n_pred and n_truth:
        # 惩罚大于所有可能的合法距离总和，使分配先最大化合法匹配数，
        # 再在合法配对中最小化总距离；不能依赖固定的大数常数。
        forbidden = (n_pred + n_truth + 1) * (float(match_distance_m) + 1.0)
        cost = np.where(distances <= match_distance_m, distances, forbidden)
        row_ind, col_ind = linear_sum_assignment(cost)
        for i, j in zip(row_ind, col_ind):
            distance = float(distances[i, j])
            if distance <= match_distance_m + 1e-12:
                matched_pairs.append((int(i), int(j), distance))

    matched_pred_indices = {i for i, _, _ in matched_pairs}
    matched_truth_indices = {j for _, j, _ in matched_pairs}
    match_records: list[dict[str, Any]] = []
    error_records: list[dict[str, float | None]] = []

    for i, j, distance in sorted(matched_pairs, key=lambda pair: (pair[1], pair[0])):
        p, t = pred[i], truth[j]
        record: dict[str, Any] = {
            "status": "TP",
            "truth_tree_id": t["tree_id"],
            "predicted_tree_id": p["tree_id"],
            "truth_index": j,
            "predicted_index": i,
            "x": p["x"],
            "y": p["y"],
            "truth_x": t["x"],
            "truth_y": t["y"],
            "horizontal_distance_m": distance,
            "truth_height_m": t["height"],
            "predicted_height_m": p["height"],
            "height_error_m": p["height"] - t["height"],
            "height_abs_error_m": abs(p["height"] - t["height"]),
            "height_relative_error": _relative_error(p["height"], t["height"]),
        }
        errors: dict[str, float | None] = {
            "height_error": p["height"] - t["height"],
            "height_abs_error": abs(p["height"] - t["height"]),
            "height_relative_error": _relative_error(p["height"], t["height"]),
        }

        if p["crown_diam"] is not None and t["crown_diam"] is not None:
            crown_error = p["crown_diam"] - t["crown_diam"]
            record.update(
                {
                    "truth_crown_diam_m": t["crown_diam"],
                    "predicted_crown_diam_m": p["crown_diam"],
                    "crown_diam_error_m": crown_error,
                    "crown_diam_abs_error_m": abs(crown_error),
                    "crown_diam_relative_error": _relative_error(
                        p["crown_diam"], t["crown_diam"]
                    ),
                }
            )
            errors.update(
                {
                    "crown_diam_error": crown_error,
                    "crown_diam_abs_error": abs(crown_error),
                    "crown_diam_relative_error": _relative_error(
                        p["crown_diam"], t["crown_diam"]
                    ),
                }
            )
        else:
            record.update(
                {
                    "truth_crown_diam_m": t["crown_diam"],
                    "predicted_crown_diam_m": p["crown_diam"],
                    "crown_diam_error_m": None,
                    "crown_diam_abs_error_m": None,
                    "crown_diam_relative_error": None,
                }
            )
            errors.update(
                {
                    "crown_diam_error": None,
                    "crown_diam_abs_error": None,
                    "crown_diam_relative_error": None,
                }
            )

        if p["crown_volume"] is not None and t["crown_volume"] is not None:
            volume_error = p["crown_volume"] - t["crown_volume"]
            record.update(
                {
                    "truth_crown_volume_m3": t["crown_volume"],
                    "predicted_crown_volume_m3": p["crown_volume"],
                    "crown_volume_error_m3": volume_error,
                    "crown_volume_abs_error_m3": abs(volume_error),
                    "crown_volume_relative_error": _relative_error(
                        p["crown_volume"], t["crown_volume"]
                    ),
                }
            )
        match_records.append(record)
        error_records.append(errors)

    false_positives = [
        {
            "status": "FP",
            "predicted_tree_id": pred[i]["tree_id"],
            "predicted_index": i,
            "x": pred[i]["x"],
            "y": pred[i]["y"],
            "height_m": pred[i]["height"],
            "nearest_truth_distance_m": (
                float(np.min(distances[i])) if n_truth else None
            ),
        }
        for i in range(n_pred)
        if i not in matched_pred_indices
    ]
    false_negatives = [
        {
            "status": "FN",
            "truth_tree_id": truth[j]["tree_id"],
            "truth_index": j,
            "x": truth[j]["x"],
            "y": truth[j]["y"],
            "height_m": truth[j]["height"],
            "nearest_prediction_distance_m": (
                float(np.min(distances[:, j])) if n_pred else None
            ),
        }
        for j in range(n_truth)
        if j not in matched_truth_indices
    ]

    tp = len(matched_pairs)
    fp = n_pred - tp
    fn = n_truth - tp
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2.0 * precision * recall / (precision + recall) if precision + recall else 0.0

    height_stats = _error_summary(error_records, "height")
    crown_stats = _error_summary(error_records, "crown_diam")

    if input_sha256 is None:
        # 没有原始文件哈希时，用预测坐标数组提供可复现的内容指纹；
        # 调用方应优先传入原始点云文件 SHA-256。
        prediction_xyz = np.asarray(
            [[p["x"], p["y"], p["height"]] for p in pred], dtype=float
        )
        hash_basis = "normalized_prediction_xy_height_sha256"
        if pred:
            input_sha256 = hash_points(prediction_xyz)
        else:
            input_sha256 = None
            hash_basis = "unavailable_no_predictions"
    else:
        hash_basis = "provided_input_sha256"

    origin = str(data_origin or "UNKNOWN").upper()
    is_synthetic = "SYNTHETIC" in origin
    if is_synthetic:
        origin = SYNTHETIC_TEST
    height_median = height_stats["median_relative_error"]
    synthetic_pass = bool(
        f1 >= f1_threshold
        and height_median is not None
        and height_median <= height_relative_error_threshold
    )

    result: dict[str, Any] = {
        "schema_version": "tree-evaluation-v1",
        "data_origin": origin,
        "test_marker": SYNTHETIC_TEST if is_synthetic else "REAL_DATA",
        "input_sha256": input_sha256,
        "input_hash": input_sha256,
        "hash_basis": hash_basis,
        "matching": {
            "method": "Hungarian assignment on XY distance with gate",
            "distance_threshold_m": float(match_distance_m),
            "coordinates": "XY only",
        },
        "counts": {
            "truth": n_truth,
            "predicted": n_pred,
            "tp": tp,
            "fp": fp,
            "fn": fn,
        },
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": float(precision),
        "recall": float(recall),
        "f1": float(f1),
        "height_error": height_stats,
        "height_errors": height_stats,
        "crown_diam_error": crown_stats,
        "crown_diameter_errors": crown_stats,
        "matches": match_records,
        "matched": match_records,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
        "unmatched_predictions": false_positives,
        "unmatched_ground_truth": false_negatives,
        "accuracy_scope": (
            "SYNTHETIC_ONLY_NOT_REAL_ACCURACY"
            if is_synthetic
            else "REAL_DATA_REQUIRES_INDEPENDENT_ANNOTATION_AND_FIELD_VALIDATION"
        ),
        "accuracy_warning": (
            "仅为合成数据算法回归，不是真实果园精度。"
            if is_synthetic
            else "真实点云结果尚未经独立真值和样地实测验证，不能宣称真实精度。"
        ),
        "real_world_accuracy_status": (
            "NOT_APPLICABLE_SYNTHETIC" if is_synthetic else "BLOCKED_EXTERNAL"
        ),
    }

    if is_synthetic:
        result["synthetic_test"] = {
            "marker": SYNTHETIC_TEST,
            "f1_threshold": float(f1_threshold),
            "height_relative_error_median_threshold": float(
                height_relative_error_threshold
            ),
            "f1": float(f1),
            "height_relative_error_median": height_median,
            "passed": synthetic_pass,
            "status": "SYNTHETIC_TEST_PASS" if synthetic_pass else "SYNTHETIC_TEST_FAIL",
            "warning": "该结果只验证可控合成样本与软件回归，不是真实果园精度。",
        }
    else:
        result["synthetic_test"] = None
        result["external_validation"] = {
            "status": "BLOCKED_EXTERNAL",
            "reason": "真实分割与参数误差需独立实测真值、标注和样地验证；当前报告不能宣称真实精度。",
            "required": ["真实点云与坐标/单位说明", "单株位置和树高真值", "冠幅/体积实测或可信参考"],
        }
    return result


def evaluate(
    predictions: Any, ground_truth: Sequence[dict[str, Any]], **kwargs: Any
) -> dict[str, Any]:
    """``evaluate_matches`` 的兼容别名。"""

    return evaluate_matches(predictions, ground_truth, **kwargs)


def evaluation_summary(result: dict[str, Any]) -> dict[str, Any]:
    """提取适合控制台/验收报告的摘要，不包含逐株明细。"""

    return {
        "data_origin": result["data_origin"],
        "input_sha256": result.get("input_sha256"),
        "counts": result["counts"],
        "f1": result["f1"],
        "height_error": result["height_error"],
        "crown_diam_error": result["crown_diam_error"],
        "synthetic_test": result.get("synthetic_test"),
        "real_world_accuracy_status": result.get("real_world_accuracy_status"),
    }


def read_truth_json(path: str | Path) -> list[dict[str, Any]]:
    """读取逐株真值 JSON（列表，或含 ``trees`` 的对象）。"""

    file_path = Path(path)
    if not file_path.exists():
        raise PointCloudError(f"真值文件不存在：{file_path}")
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PointCloudError(f"真值 JSON 读取失败 {file_path}：{exc}") from exc
    if isinstance(payload, dict):
        if "trees" not in payload:
            raise PointCloudError("真值 JSON 对象必须包含 trees 列表")
        payload = payload["trees"]
    if not isinstance(payload, list):
        raise PointCloudError("真值 JSON 必须是列表或含 trees 的对象")
    return payload
