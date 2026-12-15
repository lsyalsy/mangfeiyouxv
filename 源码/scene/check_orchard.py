#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验已生成的果园场景目录（不重建资产）。

用法：
    python run.py scene.check_orchard results/orchard_synthetic_4000
    python run.py scene.check_orchard results/orchard_synthetic_4000 --json-report check.json

检查：scene_manifest.json 中登记的文件存在且 sha256 一致；块 GLB 可解析；
orchard.sdf 的全部 URI 存在；新场景核对 MySQL 中该 plot_id 的 tree/event 数量。
历史目录的 orchard.db 仅标记为 SQLite 归档，不作为当前运行数据库。
不验证 Gazebo 实际渲染、碰撞手感、真实 DEM 或实拍贴图。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .glb_writer import parse_glb
from .sdf_writer import validate_sdf_assets


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_orchard(directory: str | Path, *, verify_mysql: bool = True) -> dict:
    root = Path(directory).resolve()
    manifest_path = root / "scene_manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"缺少 scene_manifest.json：{manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    checked_files = 0

    for relative, record in manifest.get("assets", {}).items():
        path = root / relative
        if not path.is_file():
            errors.append(f"资产缺失：{relative}")
            continue
        expected = record.get("sha256")
        if expected and sha256(path) != expected:
            errors.append(f"sha256 不一致：{relative}")
        checked_files += 1

    for block in manifest.get("blocks", []):
        for key in ("visual", "collision"):
            relative = block.get(key)
            if not relative:
                errors.append(f"块 {block.get('block_id')} 缺少 {key} 路径")
                continue
            path = root / relative
            if path.is_file():
                try:
                    parsed = parse_glb(path)
                    if not parsed["gltf"].get("meshes"):
                        errors.append(f"GLB 无 mesh：{relative}")
                except Exception as exc:
                    errors.append(f"GLB 解析失败 {relative}: {exc}")

    sdf_path = root / "orchard.sdf"
    if sdf_path.is_file():
        try:
            uris = validate_sdf_assets(sdf_path)
        except Exception as exc:
            errors.append(f"SDF 校验失败：{exc}")
            uris = []
    else:
        uris = []
        if not manifest.get("parameters", {}).get("layout_only"):
            errors.append("缺少 orchard.sdf")

    db_counts = None
    database_mode = "NOT_DECLARED"
    database_declared = isinstance(manifest.get("database"), dict)
    if database_declared:
        database_mode = "MYSQL"
        if verify_mysql:
            try:
                from webplatform.db import connect, verify_core_database
                connection = connect()
                try:
                    plot_id = manifest["database"].get("plot_id")
                    if not plot_id:
                        errors.append("manifest.database 缺少 plot_id")
                    else:
                        with connection.cursor() as cursor:
                            cursor.execute(
                                "SELECT COUNT(*) AS n FROM tree WHERE plot_id=%s", (plot_id,))
                            tree_count = int(cursor.fetchone()["n"])
                            cursor.execute(
                                "SELECT COUNT(*) AS n FROM event WHERE plot_id=%s", (plot_id,))
                            event_count = int(cursor.fetchone()["n"])
                            cursor.execute(
                                "SELECT COUNT(*) AS n FROM plot WHERE plot_id=%s", (plot_id,))
                            plot_exists = int(cursor.fetchone()["n"]) == 1
                        db_counts = {"tree": tree_count, "event": event_count}
                        if not plot_exists:
                            errors.append(f"MySQL 缺少 plot_id={plot_id}")
                        if tree_count != manifest.get("tree_count"):
                            errors.append("MySQL tree 数与 manifest 不一致")
                        expected_events = manifest["database"].get("plot_event_count")
                        if expected_events is not None and event_count != expected_events:
                            errors.append("MySQL event 数与生成时 manifest 不一致")
                        core = verify_core_database(connection)
                        if not core["ok"]:
                            errors.append("MySQL 引擎/字符集/表完整性检查未通过")
                finally:
                    connection.close()
            except Exception as exc:
                errors.append(f"MySQL 检查无法完成：{exc}")
    elif (root / "orchard.db").is_file():
        database_mode = "LEGACY_SQLITE_ARCHIVE"

    return {
        "directory": str(root),
        "passed": not errors,
        "data_origin": manifest.get("data_origin"),
        "tree_count": manifest.get("tree_count"),
        "block_count": manifest.get("block_count"),
        "checked_assets": checked_files,
        "sdf_uri_count": len(uris),
        "database_mode": database_mode,
        "database_counts": db_counts,
        "errors": errors,
        "boundary": "仅结构/哈希/数据库检查；Gazebo 实载与真实数据质量仍待 Ubuntu/外部验收",
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="校验已生成的果园场景目录")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--json-report", type=Path, default=None)
    parser.add_argument("--assets-only", action="store_true",
                        help="不连接 MySQL，仅校验文件资产；新场景的数据库项标为未核验")
    args = parser.parse_args(argv)
    try:
        report = check_orchard(args.directory, verify_mysql=not args.assets_only)
        if args.assets_only and report["database_mode"] == "MYSQL":
            report["database_mode"] = "MYSQL_UNVERIFIED_ASSETS_ONLY"
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"校验无法执行：{exc}", file=sys.stderr)
        return 2
    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
