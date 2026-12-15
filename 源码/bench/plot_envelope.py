#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""性能包络曲线出图（阶段一交付物）

读取 bench_recorder.py 产出的 *_summary.json，汇总成 CSV 并出图：
    左图：S0~S5 平均 RTF 与 0.9 阈值；INVALID 不画成 RTF=0 的柱
    右图：CPU 均值 / 内存峰值随加载级别的变化

退出码：
    0 全部 PASS；1 任一实测 FAIL；2 只有 INVALID、无结果或绘图失败。
    同时存在 FAIL 与 INVALID 时按“有任何 FAIL 返回 1”处理。

用法：
    python3 plot_envelope.py results
    python3 plot_envelope.py results --out results/performance_envelope.png
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

TIER_ORDER = {f"S{i}": i for i in range(10)}
STATUS_EXIT_CODES = {"PASS": 0, "FAIL": 1, "INVALID": 2}


def _finite_number(value):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def row_status(row: dict) -> str:
    """兼容新旧 summary，统一归一化为 PASS/FAIL/INVALID。

    新格式以 status/valid 为准；旧格式没有 status 时，无 /clock 或无 RTF
    均值视为 INVALID，有数值 RTF 时沿用 passed/阈值判定。
    """
    explicit = str(row.get("status", "")).strip().upper()
    valid = row.get("valid")
    rtf_mean = _finite_number(row.get("rtf_mean"))
    measured_samples = _finite_number(row.get("measured_samples"))

    # 证据完整性优先于任何旧版/手工写入的 PASS 标记；未知/阻塞状态不得当通过。
    if (explicit not in {"", "PASS", "FAIL"} or valid is False
            or row.get("clock_seen") is False
            or row.get("completed") is False
            or row.get("early_terminated") is True
            or row.get("simulation_interrupted") is True
            or (measured_samples is not None and measured_samples < 1)
            or rtf_mean is None):
        return "INVALID"

    target = _finite_number(row.get("target_rtf"))
    if target is None:
        target = 0.9
    # 数值均值和阈值是最终依据，同时兼容没有 status/valid 的旧 summary。
    return "PASS" if rtf_mean >= target else "FAIL"


def normalize_row(row: dict) -> dict:
    normalized = dict(row)
    status = row_status(row)
    normalized["status"] = status
    normalized["valid"] = status in {"PASS", "FAIL"}
    normalized["exit_code"] = STATUS_EXIT_CODES[status]
    return normalized


def load_summaries(results_dir: Path) -> list:
    """同一 tier 多次运行时取 created_at 最新的一份。"""
    latest = {}
    for path in sorted(results_dir.glob("*_summary.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[WARN] 跳过 {path.name}：{exc}")
            continue
        if not isinstance(data, dict):
            print(f"[WARN] 跳过 {path.name}：summary 不是 JSON 对象")
            continue
        tier = data.get("tier", "")
        if not tier:
            continue
        key = (tier, data.get("created_at", ""))
        if tier not in latest or key[1] > latest[tier][0]:
            latest[tier] = (key[1], data)

    return [normalize_row(item[1]) for item in sorted(
        latest.values(), key=lambda item: TIER_ORDER.get(item[1].get("tier", ""), 99))]


def write_csv(data: list, path: Path) -> None:
    fields = ["tier", "status", "valid", "exit_code", "rtf_mean", "rtf_p10",
              "rtf_min", "target_rtf", "clock_seen", "completed",
              "early_terminated", "measured_samples", "elapsed_s",
              "cpu_mean_pct", "cpu_max_pct", "mem_peak_mb",
              "gpu_util_mean_pct", "gpu_mem_peak_mb", "passed", "notes"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for original in data:
            row = normalize_row(original)
            writer.writerow({key: row.get(key, "") for key in fields})


def plot(data: list, path: Path) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        raise RuntimeError("缺少 matplotlib：python3 -m pip install matplotlib")

    data = [normalize_row(row) for row in data]
    tiers = [row["tier"] for row in data]
    positions = list(range(len(tiers)))
    target = _finite_number(data[0].get("target_rtf")) if data else None
    if target is None:
        target = 0.9

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.2))
    valid_rtfs = []
    for x, row in zip(positions, data):
        status = row["status"]
        value = _finite_number(row.get("rtf_mean"))
        if status == "INVALID" or value is None:
            # 不绘制高度为 0 的柱，避免把“无有效数据”误读成实测 RTF=0。
            ax1.text(x, 0.035, "INVALID", ha="center", va="bottom",
                     fontsize=8, color="#757575", rotation=90)
            continue
        color = "#2e7d32" if status == "PASS" and value >= target else "#c62828"
        if status == "PASS" and value < target:
            color = "#c62828"
        bar = ax1.bar([x], [value], width=0.6, color=color)[0]
        ax1.text(bar.get_x() + bar.get_width() / 2, value + 0.02,
                 f"{value:.2f}", ha="center", va="bottom", fontsize=8)
        valid_rtfs.append(value)

    ax1.axhline(target, color="#616161", linestyle="--", linewidth=1,
                label=f"target {target:.1f}")
    ax1.set_ylim(0, max(1.05, max(valid_rtfs) * 1.15 if valid_rtfs else 1.05))
    ax1.set_xticks(positions, tiers)
    ax1.set_ylabel("Mean RTF")
    ax1.set_title("Real-time factor by load tier")
    ax1.legend(loc="lower right", fontsize=8)

    cpu = []
    mem = []
    for row in data:
        if row["status"] == "INVALID":
            cpu.append(float("nan"))
            mem.append(float("nan"))
        else:
            cpu.append(_finite_number(row.get("cpu_mean_pct")) or 0.0)
            mem.append(_finite_number(row.get("mem_peak_mb")) or 0.0)

    ax2.plot(positions, cpu, marker="o", color="#1565c0", label="CPU mean %")
    ax2.set_ylabel("CPU mean %", color="#1565c0")
    ax2.tick_params(axis="y", labelcolor="#1565c0")
    ax2.set_title("Resource usage by load tier")
    ax2.set_xticks(positions, tiers)
    ax2.grid(axis="y", alpha=0.3)

    ax2b = ax2.twinx()
    ax2b.plot(positions, mem, marker="s", color="#ef6c00", label="RAM peak MB")
    ax2b.set_ylabel("RAM peak MB", color="#ef6c00")
    ax2b.tick_params(axis="y", labelcolor="#ef6c00")

    lines = ax2.get_lines() + ax2b.get_lines()
    ax2.legend(lines, [line.get_label() for line in lines],
               loc="upper left", fontsize=8)

    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _format_metric(value, digits: int) -> str:
    number = _finite_number(value)
    return f"{number:.{digits}f}" if number is not None else "N/A"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="汇总基线结果并出性能包络曲线")
    parser.add_argument("results_dir", type=Path, help="bench_recorder 输出目录")
    parser.add_argument("--out", type=Path, default=None, help="PNG 输出路径")
    parser.add_argument("--csv", type=Path, default=None, help="CSV 输出路径")
    parser.add_argument("--batch-exit-code", type=int, choices=[0, 1, 2], default=0,
                        help="批跑已记录的 recorder 聚合退出码，用于防止缺失 summary 被旧结果掩盖")
    args = parser.parse_args(argv)

    if not args.results_dir.is_dir():
        print(f"目录不存在：{args.results_dir}")
        return 2

    data = load_summaries(args.results_dir)
    if not data:
        print(f"{args.results_dir} 下没有 *_summary.json")
        return 2

    csv_path = args.csv or args.results_dir / "summary_table.csv"
    png_path = args.out or args.results_dir / "performance_envelope.png"
    write_csv(data, csv_path)
    print(f"CSV：{csv_path}")

    print(f"{'Tier':6s}{'RTF':>8s}{'P10':>8s}{'CPU%':>8s}{'RAM MB':>10s}  判定")
    for row in data:
        verdict = row["status"]
        print(f"{row['tier']:6s}{_format_metric(row.get('rtf_mean'), 3):>8s}"
              f"{_format_metric(row.get('rtf_p10'), 3):>8s}"
              f"{_format_metric(row.get('cpu_mean_pct'), 1):>8s}"
              f"{_format_metric(row.get('mem_peak_mb'), 0):>10s}  {verdict}")
        if verdict == "INVALID" and row.get("notes"):
            print(f"       原因：{row['notes']}")

    failed = [row["tier"] for row in data if row["status"] == "FAIL"]
    invalid = [row["tier"] for row in data if row["status"] == "INVALID"]

    try:
        plot(data, png_path)
    except RuntimeError as exc:
        print(exc)
        # 绘图依赖缺失是“图未生成”，不能把已实测的 FAIL/PASS 判定改写；
        # 无 FAIL 时仍按绘图/结果不可完整交付返回 2。
        return 1 if failed or args.batch_exit_code == 1 else 2
    print(f"图：{png_path}")
    if failed:
        print(f"实测未达标：{failed}（S2 未达标时启用 30~50 亩降级预案）")
    if invalid:
        print(f"无效/阻塞：{invalid}；不得将这些 tier 计入 RTF 达标或性能均值")

    # FAIL 优先于 INVALID：混合批次仍返回 1；只有无效时才返回 2。
    # batch 码来自实际 recorder 进程，可覆盖 summary 缺失/损坏但目录内有旧结果的情况。
    if failed or args.batch_exit_code == 1:
        return 1
    if invalid or args.batch_exit_code == 2:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
