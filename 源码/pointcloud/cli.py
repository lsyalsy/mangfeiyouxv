#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""点云真实/合成双模式命令行。

用法（在 ``源码`` 目录）::

    python -m pointcloud.cli synthetic --output pointcloud/out/synthetic_report.json
    python -m pointcloud.cli real plot.ply --output pointcloud/out/real_trees.json
    python -m pointcloud.cli real plot.laz --truth truth.json --output real_eval.json

真实 LAS/LAZ 缺少 laspy 时返回退出码 2，并提示安装可选依赖或转换格式。
合成报告只验证软件回归，不代表真实数据精度。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .evaluate import EvaluationError, evaluate_matches, read_truth_json
from .io import PointCloudError, read_point_cloud
from .pipeline import PipelineError, run_pipeline
from .synthetic import SYNTHETIC_TEST, generate_synthetic_orchard


class CLIUsageError(ValueError):
    """命令行参数或配置不合法。"""


def _json_default(value: Any) -> Any:
    # 正常报告应已转成原生类型；这里是防止 numpy 标量遗漏的最后屏障。
    try:
        import numpy as np

        if isinstance(value, np.generic):
            return value.item()
        if isinstance(value, np.ndarray):
            return value.tolist()
    except ImportError:  # pragma: no cover
        pass
    raise TypeError(f"无法序列化 JSON 类型：{type(value).__name__}")


def write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    file_path = Path(path)
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=_json_default,
        )
        file_path.write_text(text + "\n", encoding="utf-8")
    except (OSError, TypeError) as exc:
        raise PointCloudError(f"写出 JSON 报告失败 {file_path}：{exc}") from exc
    return file_path


def run_synthetic_evaluation(
    *,
    rows: int = 4,
    cols: int = 4,
    seed: int = 20261204,
    match_distance_m: float = 2.0,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成确定性合成林分、执行管线与评测，并合并顶层摘要。"""

    scene = generate_synthetic_orchard(rows=rows, cols=cols, seed=seed)
    cloud = scene.to_point_cloud()
    pipeline_report = run_pipeline(cloud, config=config)
    evaluation = evaluate_matches(
        pipeline_report["trees"],
        scene.trees,
        match_distance_m=match_distance_m,
        input_sha256=cloud.source_hash,
        data_origin=SYNTHETIC_TEST,
    )
    synthetic_test = evaluation["synthetic_test"]
    report: dict[str, Any] = {
        "schema_version": "pointcloud-synthetic-evaluation-v1",
        "data_origin": SYNTHETIC_TEST,
        "test_marker": SYNTHETIC_TEST,
        "input_sha256": cloud.source_hash,
        "input_hash": cloud.source_hash,
        "seed": seed,
        "synthetic_parameters": scene.parameters,
        "pipeline": pipeline_report,
        "evaluation": evaluation,
        # 顶层冗余常用字段，便于 verify_offline 和人工读取。
        "tree_count": pipeline_report["tree_count"],
        "trees": pipeline_report["trees"],
        "counts": evaluation["counts"],
        "tp": evaluation["tp"],
        "fp": evaluation["fp"],
        "fn": evaluation["fn"],
        "precision": evaluation["precision"],
        "recall": evaluation["recall"],
        "f1": evaluation["f1"],
        "height_error": evaluation["height_error"],
        "crown_diam_error": evaluation["crown_diam_error"],
        "matches": evaluation["matches"],
        "false_positives": evaluation["false_positives"],
        "false_negatives": evaluation["false_negatives"],
        "synthetic_test": synthetic_test,
        "accuracy_scope": "SYNTHETIC_ONLY_NOT_REAL_ACCURACY",
        "real_world_accuracy_status": "BLOCKED_EXTERNAL",
        "external_validation": {
            "status": "BLOCKED_EXTERNAL",
            "reason": "尚无真实点云、单株真值与独立样地实测；不得宣称真实 F1/树高/冠幅/体积精度。",
        },
    }
    return report


def run_real_evaluation(
    input_path: str | Path,
    *,
    truth_path: str | Path | None = None,
    match_distance_m: float = 2.0,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """读取真实点云并处理；提供真值时才计算检测/误差指标。"""

    cloud = read_point_cloud(input_path)
    pipeline_report = run_pipeline(cloud, config=config, source="REAL_DATA")
    report: dict[str, Any] = {
        "schema_version": "pointcloud-real-v1",
        "data_origin": "REAL_DATA",
        "input_sha256": cloud.source_hash,
        "input_hash": cloud.source_hash,
        "input_path": str(Path(input_path).resolve()),
        "pipeline": pipeline_report,
        "tree_count": pipeline_report["tree_count"],
        "trees": pipeline_report["trees"],
        "accuracy_scope": "REAL_REFERENCE_NOT_YET_VALIDATED",
        "real_world_accuracy_status": "BLOCKED_EXTERNAL",
        "external_validation": {
            "status": "BLOCKED_EXTERNAL",
            "reason": "真实单木分割与参数精度仍需独立真值和样地实测；当前仅输出算法结果。",
            "required": ["真实样地点云", "坐标/单位与地面基准说明", "单株位置、树高和冠幅实测真值"],
        },
    }

    if truth_path:
        truth = read_truth_json(truth_path)
        evaluation = evaluate_matches(
            pipeline_report["trees"],
            truth,
            match_distance_m=match_distance_m,
            input_sha256=cloud.source_hash,
            data_origin="REAL_DATA",
        )
        report["evaluation"] = evaluation
        report["counts"] = evaluation["counts"]
        report["f1"] = evaluation["f1"]
        report["height_error"] = evaluation["height_error"]
        report["crown_diam_error"] = evaluation["crown_diam_error"]
        report["matches"] = evaluation["matches"]
    else:
        report["evaluation"] = None
        report["metrics_status"] = "NOT_EVALUATED_NO_TRUTH"
    return report


def _load_config(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    file_path = Path(path)
    if not file_path.exists():
        raise CLIUsageError(f"配置文件不存在：{file_path}")
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CLIUsageError(f"配置文件读取失败 {file_path}：{exc}") from exc
    if not isinstance(payload, dict):
        raise CLIUsageError("点云配置 JSON 必须是对象，例如 {\"voxel_size\": 0.08}")
    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m pointcloud.cli",
        description="XYZ/CSV/PLY 点云预处理、单木参数反演与合成/真实评测",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="mode", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="PipelineConfig JSON 文件路径")
    common.add_argument("--voxel-size", type=float, help="体素大小 m；0 表示关闭")
    common.add_argument("--ground-method", choices=["ransac", "quantile"])
    common.add_argument("--ground-cell-size", type=float, help="分位数地面格网边长 m")
    common.add_argument("--min-tree-height", type=float, help="最低树高 m")
    common.add_argument("--min-peak-distance", type=float, help="峰值 NMS 最小间距 m")
    common.add_argument(
        "--no-statistical-filter", action="store_true", help="关闭统计离群点去除"
    )
    common.add_argument("--radius-filter", action="store_true", help="启用半径离群去除")
    common.add_argument("--match-distance", type=float, default=2.0, help="评测匹配门限 m")
    common.add_argument("--output", "-o", help="完整 JSON 报告输出路径；省略则仅打印摘要")

    synthetic = subparsers.add_parser(
        "synthetic", parents=[common], help="生成确定性合成果树并执行回归评测"
    )
    synthetic.add_argument("--rows", type=int, default=4)
    synthetic.add_argument("--cols", type=int, default=4)
    synthetic.add_argument("--seed", type=int, default=20261204)

    real = subparsers.add_parser(
        "real", parents=[common], help="处理真实 XYZ/CSV/PLY（LAS/LAZ 需 laspy）"
    )
    real.add_argument("input", help="点云文件路径：.xyz/.txt/.csv/.ply/.las/.laz")
    real.add_argument("--truth", help="可选逐株真值 JSON（列表或含 trees 的对象）")
    return parser


def _config_from_args(args: argparse.Namespace) -> dict[str, Any]:
    config = _load_config(args.config)
    overrides = {
        "voxel_size": args.voxel_size,
        "ground_method": args.ground_method,
        "ground_cell_size": args.ground_cell_size,
        "min_tree_height": args.min_tree_height,
        "min_peak_distance": args.min_peak_distance,
    }
    for key, value in overrides.items():
        if value is not None:
            config[key] = value
    if args.no_statistical_filter:
        config["statistical_filter"] = False
    if args.radius_filter:
        config["radius_filter"] = True
    return config


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = _config_from_args(args)
        if args.mode == "synthetic":
            report = run_synthetic_evaluation(
                rows=args.rows,
                cols=args.cols,
                seed=args.seed,
                match_distance_m=args.match_distance,
                config=config,
            )
            summary = {
                "mode": "synthetic",
                "marker": SYNTHETIC_TEST,
                "tree_count": report["tree_count"],
                "counts": report["counts"],
                "f1": report["f1"],
                "height_error": report["height_error"],
                "crown_diam_error": report["crown_diam_error"],
                "synthetic_test": report["synthetic_test"],
                "accuracy_warning": "仅为合成数据回归，不代表真实精度",
            }
        else:
            report = run_real_evaluation(
                args.input,
                truth_path=args.truth,
                match_distance_m=args.match_distance,
                config=config,
            )
            summary = {
                "mode": "real",
                "data_origin": report["data_origin"],
                "input_sha256": report["input_sha256"],
                "tree_count": report["tree_count"],
                "counts": report.get("counts"),
                "f1": report.get("f1"),
                "height_error": report.get("height_error"),
                "metrics_status": report.get("metrics_status", "EVALUATED"),
                "real_world_accuracy_status": report["real_world_accuracy_status"],
            }

        if args.output:
            output_path = write_json(args.output, report)
            summary["report"] = str(output_path.resolve())
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    except (PointCloudError, PipelineError, EvaluationError, CLIUsageError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:  # pragma: no cover
        print("错误：用户中断", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
