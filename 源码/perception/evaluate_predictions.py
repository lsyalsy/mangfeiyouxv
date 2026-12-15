#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检测与 OOD 预测 CSV 的离线指标计算（仅标准库）。

CSV 至少包含：
    y_true, y_score
其中 y_true∈{0,1}，1 表示正类/真实异常；y_score 越大越倾向于正类。
可选 OOD 列：
    ood_true, ood_score
其中 ood_true=1 表示 OOD 正样本，ood_score 越大越像 OOD。

指标：
    TP/FP/TN/FN、precision、recall、F1、FPR（负样本虚警率）、
    specificity、accuracy、AUROC（Mann-Whitney/平均秩，正确处理同分）、
    阈值—覆盖率/标记率表。

约定：
    - 分类阈值规则为 ``score >= threshold`` 判为正类；
    - ``coverage`` = score < threshold、未被标记并保留的样本比例；
    - ``flag_rate`` = score >= threshold、被标记为正类的样本比例；
    - 分母为 0 或 AUROC 只有一个类别时，相应指标为 null，并在
      ``undefined_reasons`` 中说明，绝不以 0 冒充；
    - 空输入直接抛出 PredictionDataError / CLI 返回 2。

用法（在 源码/ 目录）：
    python -m perception.evaluate_predictions predictions.csv
    python -m perception.evaluate_predictions predictions.csv --threshold 0.5
    python -m perception.evaluate_predictions predictions.csv --thresholds 0.3,0.5,0.7
    python -m perception.evaluate_predictions predictions.csv --json-report metrics.json

本模块只评价给定预测记录，不下载数据、不训练模型，也不把模拟记录称为实拍精度。
"""

from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

SCHEMA_VERSION = "1.0"
DEFAULT_THRESHOLD = 0.5


class PredictionDataError(ValueError):
    """预测 CSV、标签、分数或阈值不合法。"""


def _as_label(value: Any, *, field: str, index: int | None = None) -> int:
    location = f"第 {index} 行" if index is not None else "样本"
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        if value in (0, 1):
            return value
    elif isinstance(value, float):
        if math.isfinite(value) and value in (0.0, 1.0):
            return int(value)
    elif isinstance(value, str):
        text = value.strip()
        if text in {"0", "1"}:
            return int(text)
        try:
            numeric = float(text)
            if math.isfinite(numeric) and numeric in (0.0, 1.0):
                return int(numeric)
        except ValueError:
            pass
    raise PredictionDataError(f"{location}的 {field} 必须是 0 或 1，实际为 {value!r}")


def _as_score(value: Any, *, field: str, index: int | None = None) -> float:
    location = f"第 {index} 行" if index is not None else "样本"
    if isinstance(value, bool):
        raise PredictionDataError(f"{location}的 {field} 不能是布尔值")
    try:
        score = float(value)
    except (TypeError, ValueError) as exc:
        raise PredictionDataError(
            f"{location}的 {field} 不是数值：{value!r}"
        ) from exc
    if not math.isfinite(score):
        raise PredictionDataError(f"{location}的 {field} 必须是有限数值")
    return score


def validate_inputs(
    y_true: Sequence[Any],
    y_score: Sequence[Any],
    *,
    field_prefix: str = "y",
) -> tuple[list[int], list[float]]:
    """校验并转换标签和分数；空序列、长度不一致、非法值均明确报错。"""
    labels_in = list(y_true)
    scores_in = list(y_score)
    if not labels_in:
        raise PredictionDataError(f"{field_prefix}_true/{field_prefix}_score 没有样本")
    if len(labels_in) != len(scores_in):
        raise PredictionDataError(
            f"{field_prefix}_true 与 {field_prefix}_score 长度不同："
            f"{len(labels_in)} != {len(scores_in)}"
        )
    labels = [
        _as_label(value, field=f"{field_prefix}_true", index=index + 1)
        for index, value in enumerate(labels_in)
    ]
    scores = [
        _as_score(value, field=f"{field_prefix}_score", index=index + 1)
        for index, value in enumerate(scores_in)
    ]
    return labels, scores


def validate_threshold(threshold: Any) -> float:
    if isinstance(threshold, bool):
        raise PredictionDataError("阈值不能是布尔值")
    try:
        value = float(threshold)
    except (TypeError, ValueError) as exc:
        raise PredictionDataError(f"阈值不是数值：{threshold!r}") from exc
    if not math.isfinite(value):
        raise PredictionDataError("阈值必须是有限数值")
    return value


def auroc(y_true: Sequence[Any], y_score: Sequence[Any]) -> float | None:
    """用平均秩/Mann-Whitney U 计算 AUROC，同分取平均秩。

    若任一类别缺失则返回 None；空输入或非法输入抛出 PredictionDataError。
    分数越大越倾向正类。
    """
    labels, scores = validate_inputs(y_true, y_score)
    positive_count = sum(labels)
    negative_count = len(labels) - positive_count
    if positive_count == 0 or negative_count == 0:
        return None

    # 按分数升序；同分赋相同的平均秩（秩从 1 开始）。
    order = sorted(range(len(scores)), key=lambda index: scores[index])
    rank_sum_positive = 0.0
    position = 0
    while position < len(order):
        end = position + 1
        score = scores[order[position]]
        while end < len(order) and scores[order[end]] == score:
            end += 1
        average_rank = (position + 1 + end) / 2.0
        for index in order[position:end]:
            if labels[index] == 1:
                rank_sum_positive += average_rank
        position = end

    # U = 正例秩和 - P(P+1)/2；AUC = U/(P*N)。
    mann_whitney_u = rank_sum_positive - positive_count * (positive_count + 1) / 2.0
    value = mann_whitney_u / (positive_count * negative_count)
    # 浮点累加误差只可能产生极轻微越界；仅收窄数值误差，不掩盖逻辑错误。
    return min(1.0, max(0.0, value))


def compute_auroc(y_true: Sequence[Any], y_score: Sequence[Any]) -> float | None:
    """``auroc`` 的显式别名。"""
    return auroc(y_true, y_score)


def confusion_counts(
    y_true: Sequence[Any],
    y_score: Sequence[Any],
    threshold: Any = DEFAULT_THRESHOLD,
) -> dict[str, int]:
    """按 ``score >= threshold`` 计算 TP/FP/TN/FN。"""
    labels, scores = validate_inputs(y_true, y_score)
    cutoff = validate_threshold(threshold)
    tp = fp = tn = fn = 0
    for label, score in zip(labels, scores):
        predicted_positive = score >= cutoff
        if label == 1 and predicted_positive:
            tp += 1
        elif label == 0 and predicted_positive:
            fp += 1
        elif label == 0 and not predicted_positive:
            tn += 1
        else:
            fn += 1
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn}


def _ratio(
    numerator: int,
    denominator: int,
    *,
    reason: str,
    undefined: dict[str, str],
    metric: str,
) -> float | None:
    if denominator == 0:
        undefined[metric] = reason
        return None
    return numerator / denominator


def metrics_from_counts(tp: int, fp: int, tn: int, fn: int) -> dict[str, Any]:
    """由混淆矩阵计算指标；零分母返回 None 和原因。"""
    for name, value in (("TP", tp), ("FP", fp), ("TN", tn), ("FN", fn)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise PredictionDataError(f"{name} 必须是非负整数")

    total = tp + fp + tn + fn
    actual_positive = tp + fn
    actual_negative = tn + fp
    predicted_positive = tp + fp
    predicted_negative = tn + fn
    undefined: dict[str, str] = {}

    precision = _ratio(
        tp, predicted_positive,
        reason="NO_PREDICTED_POSITIVES", undefined=undefined, metric="precision",
    )
    recall = _ratio(
        tp, actual_positive,
        reason="NO_ACTUAL_POSITIVES", undefined=undefined, metric="recall",
    )
    if total == 0:
        f1 = None
        undefined["f1"] = "NO_SAMPLES"
    elif actual_positive == 0:
        # 没有真实正类时，即使存在 FP，F1 也不能被解释为有效的检测 F1。
        f1 = None
        undefined["f1"] = "NO_ACTUAL_POSITIVES"
    else:
        f1 = _ratio(
            2 * tp, 2 * tp + fp + fn,
            reason="F1_DENOMINATOR_ZERO", undefined=undefined, metric="f1",
        )
    fpr = _ratio(
        fp, actual_negative,
        reason="NO_ACTUAL_NEGATIVES", undefined=undefined, metric="fpr",
    )
    specificity = _ratio(
        tn, actual_negative,
        reason="NO_ACTUAL_NEGATIVES", undefined=undefined, metric="specificity",
    )
    npv = _ratio(
        tn, predicted_negative,
        reason="NO_PREDICTED_NEGATIVES", undefined=undefined, metric="npv",
    )
    accuracy = _ratio(
        tp + tn, total,
        reason="NO_SAMPLES", undefined=undefined, metric="accuracy",
    )

    if recall is None or specificity is None:
        balanced_accuracy = None
        undefined["balanced_accuracy"] = "RECALL_OR_SPECIFICITY_UNDEFINED"
    else:
        balanced_accuracy = (recall + specificity) / 2.0

    return {
        "n": total,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "confusion_matrix": {"TP": tp, "FP": fp, "TN": tn, "FN": fn},
        "actual_positives": actual_positive,
        "actual_negatives": actual_negative,
        "predicted_positives": predicted_positive,
        "predicted_negatives": predicted_negative,
        "precision": precision,
        "recall": recall,
        "sensitivity": recall,
        "tpr": recall,
        "f1": f1,
        "fpr": fpr,
        "false_alarm_rate": fpr,
        "specificity": specificity,
        "tnr": specificity,
        "npv": npv,
        "accuracy": accuracy,
        "balanced_accuracy": balanced_accuracy,
        "undefined_reasons": undefined,
    }


def _sorted_score_index(
    labels: list[int],
    scores: list[float],
) -> tuple[list[float], list[int]]:
    """返回升序分数及正例数前缀，供阈值表二分查询。"""
    pairs = sorted(zip(scores, labels), key=lambda item: item[0])
    sorted_scores = [score for score, _ in pairs]
    positive_prefix = [0]
    for _, label in pairs:
        positive_prefix.append(positive_prefix[-1] + label)
    return sorted_scores, positive_prefix


def threshold_curve(
    y_true: Sequence[Any],
    y_score: Sequence[Any],
    thresholds: Iterable[Any] | None = None,
) -> list[dict[str, Any]]:
    """计算阈值—覆盖率/标记率及各阈值下的分类指标。

    ``thresholds=None`` 时使用所有不同观测分数（升序）；显式阈值会排序并
    去重。每个阈值均按 ``score >= threshold`` 标记正类。

    每行额外包含：
        covered / coverage：score < threshold 的数量与比例；
        flagged / flag_rate：score >= threshold 的数量与比例。
    """
    labels, scores = validate_inputs(y_true, y_score)
    n = len(labels)
    total_positive = sum(labels)
    total_negative = n - total_positive
    sorted_scores, positive_prefix = _sorted_score_index(labels, scores)

    if thresholds is None:
        cutoffs = sorted(set(scores))
    else:
        cutoffs = sorted({validate_threshold(value) for value in thresholds})
        if not cutoffs:
            raise PredictionDataError("显式阈值列表不能为空")

    rows: list[dict[str, Any]] = []
    for cutoff in cutoffs:
        # left 是严格小于 cutoff 的样本数，即未标记/保留样本数。
        left = bisect.bisect_left(sorted_scores, cutoff)
        positive_below = positive_prefix[left]
        negative_below = left - positive_below

        tp = total_positive - positive_below
        fn = positive_below
        tn = negative_below
        fp = total_negative - negative_below
        row = metrics_from_counts(tp, fp, tn, fn)
        row.update({
            "threshold": cutoff,
            "covered": left,
            "coverage": left / n,
            "retained": left,
            "retention_rate": left / n,
            "flagged": n - left,
            "flag_rate": (n - left) / n,
            "selected": n - left,
            "selection_rate": (n - left) / n,
        })
        rows.append(row)
    return rows


def compute_binary_metrics(
    y_true: Sequence[Any],
    y_score: Sequence[Any],
    *,
    threshold: Any = DEFAULT_THRESHOLD,
    thresholds: Iterable[Any] | None = None,
    include_threshold_curve: bool = True,
) -> dict[str, Any]:
    """计算一组二分类/OOD 分数的完整报告。

    空输入报错；只有一个真实类别时 AUROC/FPR 或 recall 等按定义为 null，
    并写入 ``undefined_reasons``。
    """
    labels, scores = validate_inputs(y_true, y_score)
    cutoff = validate_threshold(threshold)
    counts = confusion_counts(labels, scores, cutoff)
    result = metrics_from_counts(**counts)
    positive_count = sum(labels)
    negative_count = len(labels) - positive_count

    if positive_count == 0 or negative_count == 0:
        result["auroc"] = None
        result["undefined_reasons"]["auroc"] = "BOTH_CLASSES_REQUIRED_FOR_AUROC"
    else:
        result["auroc"] = auroc(labels, scores)
    result["auroc_direction"] = "higher_score_means_positive"
    result["threshold"] = cutoff
    result["class_counts"] = {"positive": positive_count, "negative": negative_count}
    result["status"] = "OK" if positive_count and negative_count else "SINGLE_CLASS"
    if include_threshold_curve:
        result["threshold_curve"] = threshold_curve(labels, scores, thresholds)
    return result


# 便于调用方使用的语义化别名。
classification_metrics = compute_binary_metrics
calculate_metrics = compute_binary_metrics
compute_metrics = compute_binary_metrics
compute_classification_metrics = compute_binary_metrics
threshold_coverage = threshold_curve


def _read_csv_rows(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise PredictionDataError("CSV 缺少表头")
            fieldnames = [name.strip() for name in reader.fieldnames if name is not None]
            if len(set(fieldnames)) != len(fieldnames):
                raise PredictionDataError("CSV 存在重复列名")
            # DictReader 使用原始 key，因此构造规范化行。
            handle.seek(0)
            reader = csv.DictReader(handle)
            rows = []
            for raw_row in reader:
                row = {
                    (key.strip() if key is not None else key): value
                    for key, value in raw_row.items()
                    if key is not None
                }
                rows.append(row)
    except OSError as exc:
        raise PredictionDataError(f"无法读取 CSV：{path}: {exc}") from exc
    except UnicodeError as exc:
        raise PredictionDataError(f"CSV 不是有效的 UTF-8 文本：{path}: {exc}") from exc
    return rows, fieldnames


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def evaluate_csv(
    path: str | Path,
    *,
    threshold: Any = DEFAULT_THRESHOLD,
    thresholds: Iterable[Any] | None = None,
    y_true_column: str = "y_true",
    y_score_column: str = "y_score",
    ood_true_column: str = "ood_true",
    ood_score_column: str = "ood_score",
    include_threshold_curve: bool = True,
) -> dict[str, Any]:
    """从 CSV 读取检测及可选 OOD 记录并生成报告。

    若 OOD 两列都存在，每行两个值都为空时该行不参与 OOD 评价；只填一个
    则报错。两列都不存在时 OOD 状态为 NOT_EVALUATED。
    """
    csv_path = Path(path)
    if not csv_path.is_file():
        raise PredictionDataError(f"预测 CSV 不存在或不是文件：{csv_path}")

    rows, fieldnames = _read_csv_rows(csv_path)
    missing = [
        column for column in (y_true_column, y_score_column)
        if column not in fieldnames
    ]
    if missing:
        raise PredictionDataError(f"CSV 缺少必需列：{', '.join(missing)}")
    if not rows:
        raise PredictionDataError("CSV 没有数据行，无法计算指标")

    labels: list[Any] = []
    scores: list[Any] = []
    for line_number, row in enumerate(rows, start=2):
        for column in (y_true_column, y_score_column):
            if row.get(column) is None or not str(row.get(column, "")).strip():
                raise PredictionDataError(f"CSV 第 {line_number} 行的 {column} 为空")
        labels.append(_as_label(
            row[y_true_column], field=y_true_column, index=line_number
        ))
        scores.append(_as_score(
            row[y_score_column], field=y_score_column, index=line_number
        ))
    # 提前逐行校验，错误行号使用 CSV 的实际行号（含表头）。
    detection = compute_binary_metrics(
        labels,
        scores,
        threshold=threshold,
        thresholds=thresholds,
        include_threshold_curve=include_threshold_curve,
    )

    ood_present = (
        ood_true_column in fieldnames or ood_score_column in fieldnames
    )
    ood_result: dict[str, Any] | None
    ood_status = "NOT_EVALUATED"
    if ood_present:
        if ood_true_column not in fieldnames or ood_score_column not in fieldnames:
            raise PredictionDataError(
                f"OOD 列必须同时提供 {ood_true_column} 和 {ood_score_column}"
            )
        ood_labels: list[Any] = []
        ood_scores: list[Any] = []
        for line_number, row in enumerate(rows, start=2):
            true_raw = row.get(ood_true_column)
            score_raw = row.get(ood_score_column)
            true_blank = true_raw is None or not str(true_raw).strip()
            score_blank = score_raw is None or not str(score_raw).strip()
            if true_blank and score_blank:
                continue
            if true_blank or score_blank:
                raise PredictionDataError(
                    f"CSV 第 {line_number} 行的 {ood_true_column}/"
                    f"{ood_score_column} 必须同时填写或同时留空"
                )
            ood_labels.append(_as_label(
                true_raw, field=ood_true_column, index=line_number
            ))
            ood_scores.append(_as_score(
                score_raw, field=ood_score_column, index=line_number
            ))
        if not ood_labels:
            raise PredictionDataError("OOD 两列存在，但没有任何完整的 OOD 记录")
        ood_result = compute_binary_metrics(
            ood_labels,
            ood_scores,
            threshold=threshold,
            thresholds=thresholds,
            include_threshold_curve=include_threshold_curve,
        )
        ood_result["evaluated_rows"] = len(ood_labels)
        ood_status = ood_result["status"]
    else:
        ood_result = {
            "status": "NOT_EVALUATED",
            "reason": f"CSV 未提供 {ood_true_column}/{ood_score_column} 两列",
            "auroc": None,
        }

    warnings: list[str] = []
    if detection["status"] == "SINGLE_CLASS":
        warnings.append("检测 y_true 只有一个类别，部分指标及 AUROC 未定义")
    if ood_result.get("status") == "SINGLE_CLASS":
        warnings.append("OOD 真值只有一个类别，部分指标及 AUROC 未定义")

    return {
        "schema_version": SCHEMA_VERSION,
        "evaluation_type": "PREDICTION_CSV_METRICS",
        "source": str(csv_path.resolve()),
        "source_sha256": _sha256_file(csv_path),
        "data_scope": "CSV_PREDICTIONS_ONLY",
        "decision_rule": "score >= threshold",
        "coverage_definition": "coverage = (score < threshold) / n; flag_rate = (score >= threshold) / n",
        "status": detection["status"],
        "row_count": len(rows),
        "detection": detection,
        # 主任务指标的扁平别名，便于报告消费方直接读取。
        "metrics": detection,
        "ood": ood_result,
        "ood_status": ood_status,
        "warnings": warnings,
        "note": "指标仅对应所给 CSV 和标签，不代表真实实拍图库已就绪或模型已达标。",
    }


evaluate = evaluate_csv


def parse_thresholds(values: Iterable[str] | None) -> list[float] | None:
    """解析 ``--thresholds`` 的逗号分隔列表。"""
    if values is None:
        return None
    result: list[float] = []
    found = False
    for raw_group in values:
        for raw_value in raw_group.split(","):
            text = raw_value.strip()
            if not text:
                continue
            found = True
            try:
                result.append(validate_threshold(float(text)))
            except PredictionDataError as exc:
                raise PredictionDataError(f"阈值列表含非法值 {text!r}：{exc}") from exc
    if not found:
        raise PredictionDataError("--thresholds 至少需要一个数值")
    return result


def _write_json(report: dict[str, Any], destination: str | Path) -> None:
    # allow_nan=False 防止把 NaN/Infinity 写成非标准 JSON。
    text = json.dumps(
        report, ensure_ascii=False, indent=2, allow_nan=False
    ) + "\n"
    if str(destination) == "-":
        sys.stdout.write(text)
        return
    output_path = Path(destination)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(text, encoding="utf-8", newline="\n")


def _print_binary(name: str, metrics: dict[str, Any]) -> None:
    if metrics.get("status") == "NOT_EVALUATED":
        print(f"{name}：未评价（{metrics.get('reason')}）")
        return
    print(f"{name}：n={metrics['n']}, TP={metrics['tp']}, FP={metrics['fp']}, "
          f"TN={metrics['tn']}, FN={metrics['fn']}")

    def show(metric: str, label: str) -> None:
        value = metrics.get(metric)
        if value is None:
            reason = metrics.get("undefined_reasons", {}).get(metric, "UNDEFINED")
            print(f"  {label}: undefined ({reason})")
        else:
            print(f"  {label}: {value:.12g}")

    show("precision", "Precision")
    show("recall", "Recall/TPR")
    show("f1", "F1")
    show("fpr", "FPR/虚警率")
    show("auroc", "AUROC")
    show("specificity", "Specificity")
    show("accuracy", "Accuracy")
    if "threshold_curve" in metrics:
        print(f"  阈值表：{len(metrics['threshold_curve'])} 行"
              "（coverage=保留比例，flag_rate=标记比例）")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="从预测 CSV 计算 TP/FP/TN/FN、P/R/F1/FPR、AUROC 和阈值覆盖率"
    )
    parser.add_argument("csv_path", type=Path, help="包含 y_true/y_score 的 CSV")
    parser.add_argument(
        "--threshold", type=float, default=DEFAULT_THRESHOLD,
        help=f"混淆矩阵阈值，score >= threshold 判正类（默认 {DEFAULT_THRESHOLD}）",
    )
    parser.add_argument(
        "--thresholds", action="append", default=None, metavar="T1,T2,...",
        help="阈值表使用的阈值；可重复。默认使用所有不同观测分数",
    )
    parser.add_argument("--y-true-column", default="y_true")
    parser.add_argument("--y-score-column", default="y_score")
    parser.add_argument("--ood-true-column", default="ood_true")
    parser.add_argument("--ood-score-column", default="ood_score")
    parser.add_argument(
        "--no-threshold-curve", action="store_true",
        help="不输出完整阈值表（大文件时可减小 JSON）",
    )
    parser.add_argument(
        "--json-report", type=Path, default=None,
        help="将完整 JSON 报告写入文件；使用 - 输出到 stdout",
    )
    parser.add_argument("--json", action="store_true", help="将完整 JSON 输出到 stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    want_json = args.json or str(args.json_report) == "-"

    try:
        thresholds = parse_thresholds(args.thresholds)
        report = evaluate_csv(
            args.csv_path,
            threshold=args.threshold,
            thresholds=thresholds,
            y_true_column=args.y_true_column,
            y_score_column=args.y_score_column,
            ood_true_column=args.ood_true_column,
            ood_score_column=args.ood_score_column,
            include_threshold_curve=not args.no_threshold_curve,
        )
    except PredictionDataError as exc:
        if want_json or args.json_report is not None:
            error_report = {
                "schema_version": SCHEMA_VERSION,
                "evaluation_type": "PREDICTION_CSV_METRICS",
                "source": str(args.csv_path),
                "status": "ERROR",
                "error": str(exc),
                "detection": None,
                "ood": None,
            }
            try:
                if args.json:
                    _write_json(error_report, "-")
                if args.json_report is not None and str(args.json_report) != "-":
                    _write_json(error_report, args.json_report)
            except OSError as write_exc:
                print(f"报告写入失败：{write_exc}", file=sys.stderr)
        print(f"输入错误：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"文件读取失败：{exc}", file=sys.stderr)
        return 2

    try:
        if want_json:
            _write_json(report, "-")
        if args.json_report is not None and str(args.json_report) != "-":
            _write_json(report, args.json_report)
    except (OSError, ValueError) as exc:
        print(f"报告写入失败：{exc}", file=sys.stderr)
        return 2

    if not want_json:
        print(f"数据范围：{report['data_scope']}；CSV 行数：{report['row_count']}")
        _print_binary("检测", report["detection"])
        _print_binary("OOD", report["ood"])
        for warning in report["warnings"]:
            print(f"警告：{warning}")
        if args.json_report is not None:
            print(f"JSON 报告：{args.json_report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
