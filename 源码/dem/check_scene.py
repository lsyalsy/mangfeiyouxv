#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""地形场景校验（阶段一交付物）

检查 build_terrain.py 产出的 world / heightmap / meta 三者是否自洽：
尺寸、高程范围、模型位姿、PNG 位深与边长、校验和、必要插件。

用法：
    python3 check_scene.py out/terrain/mango_terrain.sdf
    python3 check_scene.py out/terrain/mango_terrain.sdf --meta out/terrain/mango_terrain_meta.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image

CHECKS = []


def check(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name, passed, detail))
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f"：{detail}" if detail else ""))


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_model(root: ET.Element):
    for model in root.iter("model"):
        if model.find(".//heightmap") is not None:
            return model
    return None


def parse_pose(text: str) -> list:
    return [float(v) for v in (text or "").split()]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="校验 Gazebo 地形 world 与高度图")
    parser.add_argument("world", type=Path, help="world SDF 路径")
    parser.add_argument("--meta", type=Path, default=None,
                        help="元数据 JSON（默认取同名 _meta.json）")
    parser.add_argument("--json-report", type=Path, default=None)
    args = parser.parse_args(argv)

    if not args.world.is_file():
        print(f"world 不存在：{args.world}")
        return 2
    meta_path = args.meta or args.world.with_name(args.world.stem + "_meta.json")
    if not meta_path.is_file():
        print(f"元数据不存在：{meta_path}")
        return 2
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    try:
        tree = ET.parse(args.world)
    except ET.ParseError as exc:
        print(f"world XML 解析失败：{exc}")
        return 2
    root = tree.getroot()
    world = root.find("world")
    check("world 节点存在", world is not None)
    if world is None:
        return 1

    check("world 名称与元数据一致",
          world.get("name") == meta.get("world_name"),
          f"{world.get('name')} vs {meta.get('world_name')}")

    model = find_model(root)
    check("存在 heightmap 模型", model is not None)
    if model is None:
        return 1

    heightmap = model.find(".//heightmap")
    uri = (heightmap.findtext("uri") or "").strip()
    check("heightmap uri 非空", bool(uri), uri)
    uri_path = uri[7:] if uri.startswith("file://") else uri
    png_path = Path(uri_path)
    if not png_path.is_absolute():
        png_path = args.world.parent / png_path
    check("高度图文件存在", png_path.is_file(), str(png_path))

    size_text = heightmap.findtext("size") or ""
    try:
        size_xyz = [float(v) for v in size_text.split()]
        check("heightmap size 为三元组", len(size_xyz) == 3, size_text)
    except ValueError:
        size_xyz = []
        check("heightmap size 可解析", False, size_text)

    if png_path.is_file():
        with Image.open(png_path) as image:
            width, height = image.size
            check("高度图为 2^n+1 正方形",
                  width == height and (width - 1) & (width - 2) == 0,
                  f"{width}×{height}")
            expected = int(meta.get("heightmap", {}).get("size", 0))
            check("高度图边长与元数据一致", width == expected,
                  f"{width} vs {expected}")
            check("高度图为 16 位", image.mode in ("I;16", "I;16B", "I"), image.mode)

        expected_sha = meta.get("checksums", {}).get("heightmap_png_sha256")
        check("高度图 sha256 一致", sha256_of(png_path) == expected_sha)

    world_sha = meta.get("checksums", {}).get("world_sdf_sha256")
    check("world sha256 与元数据一致（未被手改）", sha256_of(args.world) == world_sha)

    if len(size_xyz) == 3:
        bounds = meta.get("bounds_utm", {})
        width_m = bounds.get("maxx", 0) - bounds.get("minx", 0)
        height_m = bounds.get("maxy", 0) - bounds.get("miny", 0)
        range_m = meta.get("elevation_m", {}).get("range", 0)
        check("水平尺寸与范围一致",
              abs(size_xyz[0] - width_m) < 0.5 and abs(size_xyz[1] - height_m) < 0.5,
              f"{size_xyz[0]:.2f}×{size_xyz[1]:.2f} vs {width_m:.2f}×{height_m:.2f}")
        check("垂直尺寸与高程差一致", abs(size_xyz[2] - range_m) < 0.5,
              f"{size_xyz[2]:.2f} vs {range_m:.2f}")

    pose = parse_pose(model.findtext("pose"))
    if len(pose) >= 3:
        expected_pose = meta.get("model_pose", {})
        check("模型位姿 x/y/z 与元数据一致",
              all(abs(pose[i] - expected_pose.get(key, 0)) < 0.1
                  for i, key in enumerate(("x", "y", "z"))),
              f"{pose[:3]} vs "
              f"({expected_pose.get('x')}, {expected_pose.get('y')}, {expected_pose.get('z')})")

    static = (model.findtext("static") or "").strip().lower()
    check("地形模型为 static", static == "true", static)

    plugins = {p.get("filename") for p in world.findall("plugin")}
    for required in ("gz-sim-physics-system", "gz-sim-user-commands-system",
                     "gz-sim-scene-broadcaster-system"):
        check(f"包含插件 {required}", required in plugins)

    slope = meta.get("slope_deg", {})
    check("坡度统计合理",
          0 <= slope.get("mean", -1) <= slope.get("max", -1) <= 90,
          f"均值 {slope.get('mean')}°，最大 {slope.get('max')}°")

    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(json.dumps({
            "world": str(args.world),
            "meta": str(meta_path),
            "checks": [{"name": n, "pass": p, "detail": d} for n, p, d in CHECKS],
            "passed": all(p for _, p, _ in CHECKS),
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    failed = [name for name, passed, _ in CHECKS if not passed]
    print()
    if failed:
        print(f"未通过：{len(failed)} 项 -> {failed}")
        return 1
    print(f"全部通过（{len(CHECKS)} 项）。启动：gz sim -r {args.world}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
