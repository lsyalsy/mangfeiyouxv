#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""源码模块统一启动器：自动加载平台/版本对应的 .pydeps。

用法（在 源码/ 目录）：
    python run.py verify
    python run.py scene.build_orchard --out-dir results/scene --synthetic-terrain
    python run.py pointcloud.cli synthetic --rows 4 --cols 4
    python run.py perception.gallery_audit /path/to/gallery
    python run.py events/validate_events.py events/out/manifest_v1.json

为什么需要它：Windows 的 trae_env 可能没有 site-packages 写权限，依赖安装在
`.pydeps/win-cp312`；直接 `python -m pointcloud.cli` 不会执行 verify_offline.py
里的依赖引导。本启动器只修改当前进程 sys.path，不改变系统环境变量。
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parent
DEPS_ROOT = SOURCE_ROOT / ".pydeps"


def platform_tag() -> str:
    if sys.platform.startswith("win"):
        return "win"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "macos"
    return sys.platform.split("-")[0]


def bootstrap_deps() -> None:
    version = f"{sys.version_info.major}{sys.version_info.minor}"
    deps = DEPS_ROOT / f"{platform_tag()}-cp{version}"
    if deps.is_dir():
        sys.path.insert(0, str(deps))
    # 源码根目录必须在 sys.path 首位，保证 scene/pointcloud 等包可导入。
    if str(SOURCE_ROOT) not in sys.path:
        sys.path.insert(0, str(SOURCE_ROOT))


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] in {"-h", "--help"}:
        print(__doc__)
        return 0 if arguments else 2
    bootstrap_deps()

    target = arguments[0]
    sys.argv = [target, *arguments[1:]]
    if target == "verify":
        script = SOURCE_ROOT / "scripts" / "verify_offline.py"
        runpy.run_path(str(script), run_name="__main__")
        return 0
    if target.endswith(".py") or "/" in target or "\\" in target:
        script = Path(target)
        if not script.is_absolute():
            script = (Path.cwd() / script).resolve()
        if not script.is_file():
            print(f"脚本不存在：{script}", file=sys.stderr)
            return 2
        runpy.run_path(str(script), run_name="__main__")
        return 0

    module_name = target if target.startswith("src.") else target
    try:
        runpy.run_module(module_name, run_name="__main__", alter_sys=True)
    except ModuleNotFoundError as exc:
        print(f"模块或依赖不存在：{exc}", file=sys.stderr)
        print("请先按 README 安装 requirements-offline.txt；Ubuntu 优先安装系统 python3-scipy 等。",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
