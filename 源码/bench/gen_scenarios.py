#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""性能基线场景矩阵生成器（阶段一交付物）

按项目《PROJECT_MEMORY.md》§8 的 S0~S5 逐级加载口径生成 scenarios.yaml，
作为基线测试的单一配置来源。场景本身由后续 launch/world 脚本按 tier 组装，
本脚本只负责把"每一级加载什么、跑多久、判定阈值"固定下来。

用法：
    python3 gen_scenarios.py                       # 生成 ./scenarios.yaml
    python3 gen_scenarios.py --duration 600 --out bench/scenarios.yaml
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

TIERS = [
    {
        "id": "S0", "name": "空地形",
        "trees": 0, "camera": False, "wind": False, "deposition": False,
        "events": False, "rerun": False,
        "purpose": "纯物理+渲染下限，测最高 RTF",
    },
    {
        "id": "S1", "name": "1000 株",
        "trees": 1000, "camera": False, "wind": False, "deposition": False,
        "events": False, "rerun": False,
        "purpose": "分块合并在小规模下的开销",
    },
    {
        "id": "S2", "name": "4000 株",
        "trees": 4000, "camera": False, "wind": False, "deposition": False,
        "events": False, "rerun": False,
        "purpose": "目标规模，决定是否需要降级到 30~50 亩",
    },
    {
        "id": "S3", "name": "+ 相机 720p@10fps",
        "trees": 4000, "camera": True, "wind": False, "deposition": False,
        "events": False, "rerun": False,
        "purpose": "相机是最大单项开销，验证限帧收益",
    },
    {
        "id": "S4", "name": "+ 风场 + 沉积",
        "trees": 4000, "camera": True, "wind": True, "deposition": True,
        "events": False, "rerun": False,
        "purpose": "物理插件叠加后的余量",
    },
    {
        "id": "S5", "name": "+ 事件注入 + Rerun",
        "trees": 4000, "camera": True, "wind": True, "deposition": True,
        "events": True, "rerun": True,
        "purpose": "全链路满配，确认仍满足 RTF ≥0.9",
    },
]


def render_yaml(duration: int, warmup: int, target_rtf: float, seed: int) -> str:
    lines = [
        "# 性能基线场景矩阵（由 gen_scenarios.py 生成，勿手改结构）",
        "# 生成时间已省略，保证同参数生成内容可复现",
        "# 判定：每个 tier 达到 target_rtf 即为通过；S2 不达标则启用 30~50 亩降级预案",
        "schema_version: '1.0'",
        f"seed: {seed}",
        f"target_rtf: {target_rtf}",
        f"duration_s: {duration}",
        f"warmup_s: {warmup}",
        "tiers:",
    ]
    for tier in TIERS:
        lines.append(f"  - id: {tier['id']}")
        lines.append(f"    name: \"{tier['name']}\"")
        lines.append(f"    purpose: \"{tier['purpose']}\"")
        lines.append(f"    trees: {tier['trees']}")
        lines.append(f"    camera: {str(tier['camera']).lower()}")
        lines.append(f"    wind: {str(tier['wind']).lower()}")
        lines.append(f"    deposition: {str(tier['deposition']).lower()}")
        lines.append(f"    events: {str(tier['events']).lower()}")
        lines.append(f"    rerun: {str(tier['rerun']).lower()}")
        lines.append(f"    duration_s: {duration}")
        lines.append(f"    warmup_s: {warmup}")
        lines.append(f"    target_rtf: {target_rtf}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成 S0~S5 性能基线场景矩阵")
    parser.add_argument("--out", type=Path, default=Path("scenarios.yaml"))
    parser.add_argument("--duration", type=int, default=300, help="每级采集时长（墙钟秒）")
    parser.add_argument("--warmup", type=int, default=20, help="预热时长，不计入统计")
    parser.add_argument("--target-rtf", type=float, default=0.9, help="RTF 判定阈值")
    parser.add_argument("--seed", type=int, default=20261204, help="随机种子（事件库对齐）")
    args = parser.parse_args(argv)

    if args.duration <= 0 or args.warmup < 0:
        parser.error("--duration 必须为正，--warmup 不能为负")
    if args.warmup >= args.duration:
        parser.error("--warmup 必须小于 --duration")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        render_yaml(args.duration, args.warmup, args.target_rtf, args.seed),
        encoding="utf-8", newline="\n")

    print(f"已生成 {args.out}：{len(TIERS)} 级，每级 {args.duration}s，"
          f"预热 {args.warmup}s，RTF 阈值 {args.target_rtf}")
    for tier in TIERS:
        print(f"  {tier['id']}  {tier['name']:14s} 株数 {tier['trees']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
