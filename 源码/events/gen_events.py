#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事件库生成器（阶段一交付物）

按《项目设计文档/芒飞有序_数据模型Schema.md》§3.2 event 表与 §6.1 JSON 结构，
生成可复现的事件库（默认 30 组），供事件注入器、仿真实验与复现三件套使用。

用法：
    python gen_events.py --out out                      # 30 组，默认参数
    python gen_events.py --out out --groups 1 --events-per-group 100
    python gen_events.py --out out --seed 20261204 --tree-count 4000

口径说明：
- 树锚点用 3×4 m 规则网格占位，阶段二接入真实株级属性表后替换；
- x/y 为 UTM 47N 平面上以地块左下角为原点的局部坐标，正式实验须按 DEM 实际范围
  修改 --origin-e/--origin-n 与地块尺寸；
- z 为占位高程（基准 + 12° 坡面），阶段二由 DEM 采样替换；
- 默认处置策略为 suspected_spray15：SUSPECTED→SPRAY_UP（剂量因子 1.15），
  UNKNOWN→RECHECK，CONFIRMED 普通→SPRAY_UP（1.40），severity>=5 且 REAL→STOP；
  v1_recheck 仅用于复现旧归档，此时 SUSPECTED/UNKNOWN 均为 RECHECK；
  DECOY 中保留约 10% 的 CONFIRMED 作为误喷缺陷样本（用于虚警专项统计）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import sys
from datetime import datetime
from pathlib import Path

try:  # 支持 ``python -m events.gen_events`` 与直接执行脚本两种方式。
    from .prescription import (
        DEFAULT_DISPOSITION_POLICY,
        DISPOSITION_POLICIES,
        DOSE_VERSION,
        LEGACY_POLICY,
        SUPPORTED_DOSE_VERSIONS,
        V1_GENERATOR_VERSION,
        action_for_disposal,
        validate_dose_version,
        validate_policy,
    )
except ImportError:  # pragma: no cover - 直接脚本/文件加载的兼容分支
    _source_root = str(Path(__file__).resolve().parents[1])
    if _source_root not in sys.path:
        sys.path.insert(0, _source_root)
    from events.prescription import (
        DEFAULT_DISPOSITION_POLICY,
        DISPOSITION_POLICIES,
        DOSE_VERSION,
        LEGACY_POLICY,
        SUPPORTED_DOSE_VERSIONS,
        V1_GENERATOR_VERSION,
        action_for_disposal,
        validate_dose_version,
        validate_policy,
    )

SCHEMA_VERSION = "1.0"
GENERATOR_VERSION = "1.1.0"
# 固定默认日期：禁止用运行当天，否则跨日同种子重跑会改变 event_id/evidence。
DEFAULT_EVENT_DATE = "20261204"

CATEGORIES = ["PEST", "DISEASE", "GROWTH", "FOREIGN", "FIRE"]
CATEGORY_WEIGHTS = [0.28, 0.28, 0.18, 0.16, 0.10]
DECOY_TYPES = ["REFLECTIVE_FILM", "FRUIT_BAG", "LEAF_PILE", "WATER_STAIN", "MULCH_FILM"]

LIMITS = {
    "severity": (1, 5),
    "radius": (15.0, 40.0),
    "events_per_group": (1, 500),
}


def _setup_stdout() -> None:
    """Windows 控制台默认编码可能不是 UTF-8，统一一下避免中文报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def build_trees(width_m: float, height_m: float, row_spacing_m: float,
                tree_spacing_m: float, tree_count: int, rng: random.Random) -> dict:
    """生成规则网格树锚点，返回 {(row, col): (tree_id, x, y)}。"""
    rows = max(1, int(height_m // row_spacing_m))
    cols = max(1, int(width_m // tree_spacing_m))
    slots = [(r, c) for r in range(rows) for c in range(cols)]

    if 0 < tree_count < len(slots):
        step = len(slots) / tree_count
        slots = [slots[int(i * step)] for i in range(tree_count)]

    trees = {}
    for r, c in slots:
        tree_id = f"R{r + 1:02d}-T{c + 1:02d}"
        x = c * tree_spacing_m + tree_spacing_m / 2.0
        y = r * row_spacing_m + row_spacing_m / 2.0
        trees[(r, c)] = (tree_id, x, y)
    return trees


def slope_elevation(x: float, y: float, base_elev_m: float, slope_deg: float) -> float:
    """占位高程：沿 +y 方向的匀坡。"""
    return round(base_elev_m + math.tan(math.radians(slope_deg)) * y, 2)


def pick_position(rng: random.Random, width_m: float, height_m: float,
                  centers: list, cluster_prob: float, cluster_sigma_m: float,
                  slope_bias: str) -> tuple:
    """聚簇 + 坡位偏置采样，返回 (x, y)。"""
    for _ in range(100):
        if rng.random() < cluster_prob:
            cx, cy = rng.choice(centers)
            x = rng.gauss(cx, cluster_sigma_m)
            y = rng.gauss(cy, cluster_sigma_m)
        else:
            x = rng.uniform(0.0, width_m)
            y = rng.uniform(0.0, height_m)
        x = min(max(x, 2.0), width_m - 2.0)
        y = min(max(y, 2.0), height_m - 2.0)

        if slope_bias == "upper":
            weight = 0.25 + 0.75 * (y / height_m)
        elif slope_bias == "lower":
            weight = 0.25 + 0.75 * (1.0 - y / height_m)
        else:
            weight = 1.0
        if rng.random() < weight:
            return x, y
    return x, y


def make_event(rng: random.Random, seq: int, date_str: str, plot_id: str,
               category: str, truth: str, severity: int, tree_list: list,
               width_m: float, height_m: float, base_elev_m: float,
               slope_deg: float, radius_range: tuple,
               trigger_window: str,
               disposition_policy: str = DEFAULT_DISPOSITION_POLICY) -> dict:
    """生成单条事件记录，字段与 Schema §3.2 完全一致。"""
    tree_id = None
    anchored = category in ("PEST", "DISEASE", "GROWTH")
    if tree_list and (anchored or rng.random() < 0.3):
        tree_id, x, y = rng.choice(tree_list)
    else:
        x = rng.uniform(2.0, width_m - 2.0)
        y = rng.uniform(2.0, height_m - 2.0)

    z = slope_elevation(x, y, base_elev_m, slope_deg)

    if truth == "REAL":
        if rng.random() < 0.05:
            disposal = "UNKNOWN"
        elif severity >= 3:
            disposal = "CONFIRMED"
        else:
            disposal = "SUSPECTED"
        evidence = f"evidence/{date_str}/{tree_id or 'XY'}_{category.lower()}.jpg"
    else:
        roll = rng.random()
        disposal = "SUSPECTED" if roll < 0.60 else ("UNKNOWN" if roll < 0.90 else "CONFIRMED")
        decoy_type = rng.choice(DECOY_TYPES)
        evidence = f"evidence/{date_str}/{tree_id or 'XY'}_decoy_{decoy_type.lower()}.jpg"

    action = action_for_disposal(disposal, severity, truth, disposition_policy)

    return {
        "event_id": f"EV-{date_str}-{seq:04d}",
        "plot_id": plot_id,
        "tree_id": tree_id,
        "x": round(x, 2),
        "y": round(y, 2),
        "z": z,
        "category": category,
        "severity": severity,
        "truth_label": truth,
        "evidence_img": evidence,
        "trigger_radius_m": round(rng.uniform(*radius_range), 1),
        "trigger_window": trigger_window,
        "disposal": disposal,
        "action": action,
        "status": "PENDING",
    }


def _effective_policy(args: argparse.Namespace) -> str:
    """兼容旧测试/调用方手工构造的 Namespace。"""
    policy = getattr(args, "disposition_policy", None)
    if policy is None:
        policy = (LEGACY_POLICY if getattr(args, "generator_version", None)
                  == V1_GENERATOR_VERSION else DEFAULT_DISPOSITION_POLICY)
    return validate_policy(policy)


def _effective_dose_version(args: argparse.Namespace) -> str:
    dose_version = getattr(args, "dose_version", None)
    if dose_version is None:
        dose_version = DOSE_VERSION
    return validate_dose_version(dose_version)


def generate_group(group_idx: int, args: argparse.Namespace) -> tuple:
    """生成一组事件库，返回 (事件列表, 组种子)。"""
    group_seed = args.seed + group_idx * 7919
    rng = random.Random(group_seed)
    date_str = args.date

    trees = build_trees(args.width_m, args.height_m, args.row_spacing_m,
                        args.tree_spacing_m, args.tree_count, rng)
    tree_list = list(trees.values())
    centers = [(rng.uniform(0.0, args.width_m), rng.uniform(0.0, args.height_m))
               for _ in range(args.clusters)]

    count = max(1, int(round(args.events_per_group *
                             rng.uniform(1.0 - args.count_jitter,
                                         1.0 + args.count_jitter))))
    count = min(count, LIMITS["events_per_group"][1])

    events = []
    for i in range(count):
        category = rng.choices(CATEGORIES, weights=CATEGORY_WEIGHTS, k=1)[0]
        truth = "DECOY" if rng.random() < args.decoy_ratio else "REAL"

        if truth == "REAL":
            severity = rng.choices([1, 2, 3, 4, 5],
                                   weights=[0.30, 0.30, 0.20, 0.15, 0.05], k=1)[0]
        else:
            severity = rng.choices([1, 2, 3], weights=[0.40, 0.35, 0.25], k=1)[0]

        event = make_event(rng, args._seq + i + 1, date_str, args.plot_id,
                           category, truth, severity, tree_list,
                           args.width_m, args.height_m, args.base_elev_m,
                           args.slope_deg, (args.radius_min, args.radius_max),
                           args.trigger_window, _effective_policy(args))
        events.append(event)

    args._seq += count
    return events, group_seed


def write_group(out_dir: Path, lib_version: str, group_idx: int, group_seed: int,
                events: list, args: argparse.Namespace) -> dict:
    """写单组 JSON，返回 manifest 条目。"""
    filename = f"events_{lib_version}_g{group_idx + 1:02d}_s{group_seed}.json"
    path = out_dir / filename
    payload = {
        "schema_version": SCHEMA_VERSION,
        "lib_version": lib_version,
        "seed": group_seed,
        "plot_id": args.plot_id,
        "events": events,
    }
    if getattr(args, "_write_policy_metadata", False):
        payload["disposition_policy"] = _effective_policy(args)
        payload["dose_version"] = _effective_dose_version(args)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")

    # 按落盘字节计算哈希，避免 Windows 换行转换导致跨平台不一致
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    category_counts = {c: 0 for c in CATEGORIES}
    truth_counts = {"REAL": 0, "DECOY": 0}
    for event in events:
        category_counts[event["category"]] += 1
        truth_counts[event["truth_label"]] += 1

    return {
        "file": filename,
        "seed": group_seed,
        "event_count": len(events),
        "category_counts": category_counts,
        "truth_counts": truth_counts,
        "sha256": digest,
    }


def build_manifest(groups: list, args: argparse.Namespace, lib_version: str) -> dict:
    """汇总 manifest，供校验器与复现三件套使用。"""
    category_totals = {c: 0 for c in CATEGORIES}
    truth_totals = {"REAL": 0, "DECOY": 0}
    for group in groups:
        for key in category_totals:
            category_totals[key] += group["category_counts"][key]
        for key in truth_totals:
            truth_totals[key] += group["truth_counts"][key]

    config = {
        "plot_id": args.plot_id,
        "groups": args.groups,
        "events_per_group": args.events_per_group,
        "count_jitter": args.count_jitter,
        "decoy_ratio": args.decoy_ratio,
        "clusters": args.clusters,
        "cluster_prob": args.cluster_prob,
        "cluster_sigma_m": args.cluster_sigma_m,
        "slope_bias": args.slope_bias,
        "radius_min_m": args.radius_min,
        "radius_max_m": args.radius_max,
        "width_m": args.width_m,
        "height_m": args.height_m,
        "row_spacing_m": args.row_spacing_m,
        "tree_spacing_m": args.tree_spacing_m,
        "base_elev_m": args.base_elev_m,
        "slope_deg": args.slope_deg,
        "origin_e": args.origin_e,
        "origin_n": args.origin_n,
        "trigger_window": args.trigger_window,
        "seed": args.seed,
        "date": args.date,
        "category_weights": dict(zip(CATEGORIES, CATEGORY_WEIGHTS)),
        "decoy_types": DECOY_TYPES,
    }
    if args.generator_version != V1_GENERATOR_VERSION:
        # 1.0.0 的旧 manifest 没有 tree_count；仅新版添加，保证旧档逐字节重建。
        config["tree_count"] = args.tree_count
    if getattr(args, "_write_policy_metadata", False):
        # 旧 1.0.0 归档缺这两个字段；不得为了“补齐默认值”改变其 manifest 字节。
        config["disposition_policy"] = _effective_policy(args)
        config["dose_version"] = _effective_dose_version(args)

    return {
        "schema_version": SCHEMA_VERSION,
        "lib_version": lib_version,
        "generator_version": args.generator_version,
        **({"created_at": args.created_at} if args.created_at else {}),
        "config": config,
        "totals": {
            "groups": len(groups),
            "events": truth_totals["REAL"] + truth_totals["DECOY"],
            "category_counts": category_totals,
            "truth_counts": truth_totals,
        },
        "groups": groups,
    }


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="生成可复现的事件库（五类事件 + 真伪混合 + 聚簇/坡位偏置）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--out", type=Path, default=Path("out"), help="输出目录")
    parser.add_argument("--lib-version", default="v1", help="事件库版本")
    parser.add_argument("--groups", type=int, default=30, help="事件库组数")
    parser.add_argument("--events-per-group", type=int, default=120, help="每组事件数基准")
    parser.add_argument("--count-jitter", type=float, default=0.2, help="组内事件数抖动比例")
    parser.add_argument("--seed", type=int, default=20261204, help="基础随机种子")
    parser.add_argument("--date", default=DEFAULT_EVENT_DATE,
                        help=f"事件日期 YYYYMMDD（默认固定 {DEFAULT_EVENT_DATE}，保证复现）")
    parser.add_argument("--created-at", default="",
                        help="可选 manifest 创建时间；默认不写，禁止自动取当前时间")
    parser.add_argument("--generator-version", default=GENERATOR_VERSION,
                        help=argparse.SUPPRESS)
    parser.add_argument("--disposition-policy", choices=DISPOSITION_POLICIES,
                        default=None, help="处置策略；1.0.0 未指定时沿用 v1_recheck")
    parser.add_argument("--dose-version", choices=SUPPORTED_DOSE_VERSIONS,
                        default=None, help="处方剂量映射版本")
    parser.add_argument("--plot-id", default="P01", help="地块编号")
    parser.add_argument("--width-m", type=float, default=235.0, help="地块东西向长度（m）")
    parser.add_argument("--height-m", type=float, default=280.0, help="地块南北向长度（m）")
    parser.add_argument("--row-spacing-m", type=float, default=3.0, help="行距（m）")
    parser.add_argument("--tree-spacing-m", type=float, default=4.0, help="株距（m）")
    parser.add_argument("--tree-count", type=int, default=4000,
                        help="树锚点数量，0 表示用满网格（默认取 4000 株）")
    parser.add_argument("--base-elev-m", type=float, default=1420.0, help="占位基准高程（m）")
    parser.add_argument("--slope-deg", type=float, default=12.0, help="占位坡度（度）")
    parser.add_argument("--origin-e", type=float, default=470000.0,
                        help="UTM 47N 东向原点（占位值，正式实验按 DEM 修改）")
    parser.add_argument("--origin-n", type=float, default=2930000.0,
                        help="UTM 47N 北向原点（占位值，正式实验按 DEM 修改）")
    parser.add_argument("--decoy-ratio", type=float, default=0.40,
                        help="DECOY 比例（3 真 2 假 = 0.4）")
    parser.add_argument("--clusters", type=int, default=6, help="聚簇中心数")
    parser.add_argument("--cluster-prob", type=float, default=0.7, help="落在聚簇内的概率")
    parser.add_argument("--cluster-sigma-m", type=float, default=18.0, help="聚簇标准差（m）")
    parser.add_argument("--slope-bias", choices=["none", "upper", "lower"], default="none",
                        help="坡位偏置：偏上坡/偏下坡/无")
    parser.add_argument("--radius-min", type=float, default=15.0, help="触发半径下限（m）")
    parser.add_argument("--radius-max", type=float, default=40.0, help="触发半径上限（m）")
    parser.add_argument("--trigger-window", default="0-3600", help="触发时间窗（仿真秒）")

    args = parser.parse_args(argv)
    explicit_policy = args.disposition_policy is not None
    explicit_dose = args.dose_version is not None
    if args.generator_version == V1_GENERATOR_VERSION and not explicit_policy:
        # 无字段的 1.0.0 旧档只能按旧规则解释；不能使用新默认动作。
        args.disposition_policy = LEGACY_POLICY
    if args.disposition_policy is None:
        args.disposition_policy = DEFAULT_DISPOSITION_POLICY
    if args.dose_version is None:
        args.dose_version = DOSE_VERSION
    validate_policy(args.disposition_policy)
    validate_dose_version(args.dose_version)
    # 只有旧版本按原样重建时省略新字段；显式指定任一新参数都要留下审计信息。
    args._write_policy_metadata = (
        args.generator_version != V1_GENERATOR_VERSION
        or explicit_policy or explicit_dose
    )

    if not (0.0 <= args.decoy_ratio <= 1.0):
        parser.error("--decoy-ratio 必须在 [0, 1]")
    if args.radius_min > args.radius_max:
        parser.error("--radius-min 不能大于 --radius-max")
    if not (1 <= args.groups <= 100):
        parser.error("--groups 必须在 1~100")
    if not (LIMITS["events_per_group"][0] <= args.events_per_group <= LIMITS["events_per_group"][1]):
        parser.error(f"--events-per-group 必须在 {LIMITS['events_per_group']}")
    if not re.fullmatch(r"\d{8}", args.date):
        parser.error("--date 必须为 YYYYMMDD 八位数字")
    else:
        try:
            datetime.strptime(args.date, "%Y%m%d")
        except ValueError:
            parser.error("--date 不是有效日历日（YYYYMMDD）")
    if args.created_at:
        try:
            datetime.fromisoformat(args.created_at)
        except ValueError:
            parser.error("--created-at 必须为 ISO8601 时间，例如 2026-12-04T00:00:00")
    args._seq = 0
    return args


def main(argv=None) -> int:
    _setup_stdout()
    args = parse_args(argv)
    out_dir = args.out
    out_dir.mkdir(parents=True, exist_ok=True)

    groups = []
    for idx in range(args.groups):
        events, group_seed = generate_group(idx, args)
        groups.append(write_group(out_dir, args.lib_version, idx, group_seed, events, args))
        print(f"[{idx + 1:02d}/{args.groups}] {groups[-1]['file']}  "
              f"{len(events)} 条  seed={group_seed}")

    manifest = build_manifest(groups, args, args.lib_version)
    manifest_path = out_dir / f"manifest_{args.lib_version}.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n")

    totals = manifest["totals"]
    print(f"\n完成：{totals['groups']} 组 / {totals['events']} 条事件")
    print(f"  真事件 {totals['truth_counts']['REAL']}，诱饵 {totals['truth_counts']['DECOY']}")
    print(f"  分类：{totals['category_counts']}")
    print(f"  manifest：{manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
