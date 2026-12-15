#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把果园地形与分块模型合并进 PX4 v1.15.2 / Gazebo Harmonic 默认世界。

合并策略是“PX4 为底、只追加果园模型”：

* 完整保留 default 的 physics、world 级 plugin、GUI、scene、大气、磁场、
  光照和球面坐标等配置；
* 删除 default 的 ``ground_plane``，避免与果园地形重叠；
* 只从 orchard 复制 ``terrain``、``block_*``、``obstacle_*`` 三类 model；
* 不复制 orchard 的 physics/plugin/scene/light/gravity，也不修改 model pose。

果园中的 URI 都是相对于 ``orchard.sdf`` 的，因此输出必须与该文件位于同一
目录。本模块不访问 WSL、不启动 Gazebo，也不执行飞行相关操作。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from .sdf_writer import SDFError, validate_sdf_assets

SDF_VERSION = "1.9"
DEFAULT_WORLD_NAME = "mango_orchard"

DATA_ORIGIN = "PUBLIC_DEM_SITE_UNCONFIRMED"
SITE_STATUS = "SITE_UNCONFIRMED"
WARNING = (
    "候选 DEM 与场景来源为 PUBLIC_DEM_SITE_UNCONFIRMED；"
    "这不是已确认样地，未做事件坐标配准，也不是飞行安全许可。"
    "不得将该世界用于证明真实地块边界、事件位置、飞行安全或作业许可。"
)

# PX4 v1.15.2 default.sdf 中的 world 级插件。filename 与 name 必须同时保留，
# 其中 IMU、气压、NavSat、Contact、Sensors 是机载传感器/碰撞链路的关键项。
REQUIRED_PLUGINS: tuple[tuple[str, str], ...] = (
    ("gz-sim-physics-system", "gz::sim::systems::Physics"),
    ("gz-sim-user-commands-system", "gz::sim::systems::UserCommands"),
    ("gz-sim-scene-broadcaster-system", "gz::sim::systems::SceneBroadcaster"),
    ("gz-sim-contact-system", "gz::sim::systems::Contact"),
    ("gz-sim-imu-system", "gz::sim::systems::Imu"),
    ("gz-sim-air-pressure-system", "gz::sim::systems::AirPressure"),
    ("gz-sim-apply-link-wrench-system", "gz::sim::systems::ApplyLinkWrench"),
    ("gz-sim-navsat-system", "gz::sim::systems::NavSat"),
    ("gz-sim-sensors-system", "gz::sim::systems::Sensors"),
)

# 这些直接子元素只能来自 PX4 default，不能从 orchard 再追加一份。
PX4_ONLY_TAGS = (
    "physics", "plugin", "gui", "scene", "atmosphere", "magnetic_field",
    "light", "gravity", "spherical_coordinates",
)


class PX4WorldError(ValueError):
    """输入世界结构、模型名称或输出位置不合法。"""


@dataclass
class MergedWorld:
    """内存中的合并结果及用于 manifest 的计数。"""

    tree: ET.ElementTree
    imported_names: list[str]
    terrain_count: int
    source_block_count: int
    source_obstacle_count: int
    ground_planes_removed: int
    px4_retained_model_count: int
    validation: dict = field(default_factory=dict)


def sha256_file(path: str | Path) -> str:
    """按文件字节计算 SHA-256，避免依赖场景生成流程的其他模块。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_path_for(output: str | Path) -> Path:
    """返回 ``<output>.manifest.json``，例如 ``sitl.sdf.manifest.json``。"""
    return Path(f"{output}.manifest.json")


def _read_world(path: str | Path, label: str) -> tuple[ET.ElementTree, ET.Element]:
    """读取只有一个 world 的 SDF，并给出清晰的中文错误。"""
    source = Path(path)
    try:
        tree = ET.parse(source)
    except ET.ParseError as exc:
        raise PX4WorldError(f"{label} XML 解析失败：{source}：{exc}") from exc
    root = tree.getroot()
    if root.tag != "sdf":
        raise PX4WorldError(f"{label} 根元素不是 <sdf>：{source}")
    worlds = root.findall("world")
    if len(worlds) != 1:
        raise PX4WorldError(f"{label} 必须恰好包含一个直接 <world>，实际为 {len(worlds)}")
    return tree, worlds[0]


def _model_name(model: ET.Element) -> str:
    return (model.get("name") or "").strip()


def _is_imported_model(name: str, *, exclude_blocks: bool) -> bool:
    """terrain 始终保留；exclude_blocks 时 block 与 obstacle 均不移植。"""
    if name == "terrain":
        return True
    if exclude_blocks:
        return False
    return name.startswith("block_") or name.startswith("obstacle_")


def _plugin_identities(world: ET.Element) -> list[tuple[str, str]]:
    """只统计 world 的直接子 plugin，不混入 GUI 内部插件。"""
    return [
        (plugin.get("filename") or "", plugin.get("name") or "")
        for plugin in world.findall("plugin")
    ]


def _model_names(world: ET.Element) -> list[str]:
    return [_model_name(model) for model in world.findall("model")]


def _count_prefix(names: Sequence[str], prefix: str) -> int:
    return sum(name.startswith(prefix) for name in names)


def _check_unique_names(names: Sequence[str], label: str) -> None:
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    if duplicates:
        raise PX4WorldError(f"{label} 存在重复 model 名称：{', '.join(duplicates)}")


def _validate_plugins(
    original: Sequence[tuple[str, str]],
    merged_world: ET.Element,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """确认 PX4 原有插件全部保留，且九个必需插件的文件名/名称仍匹配。"""
    actual = _plugin_identities(merged_world)
    original_counts = Counter(original)
    actual_counts = Counter(actual)
    missing = original_counts - actual_counts
    if missing:
        missing_text = ", ".join(
            f"{filename} ({name})" for (filename, name), count in missing.items()
            for _ in range(count)
        )
        raise PX4WorldError(f"合并后丢失 PX4 world 级插件：{missing_text}")

    actual_set = set(actual)
    absent_required = [
        f"{filename} ({name})" for filename, name in REQUIRED_PLUGINS
        if (filename, name) not in actual_set
    ]
    if absent_required:
        raise PX4WorldError(
            "PX4 必需插件 filename/name 不完整：" + ", ".join(absent_required)
        )
    return original, actual


def build_merged_world(
    px4_default: str | Path,
    orchard: str | Path,
    *,
    world_name: str = DEFAULT_WORLD_NAME,
    exclude_blocks: bool = False,
) -> MergedWorld:
    """解析并合并两个 SDF，不写文件、不校验资产是否存在。

    ``world_name`` 只修改输出 world 名称；所有被复制 model 的元素（包括
    pose）均通过 ``deepcopy`` 原样保留，不做坐标原点或海拔配准。
    """
    if not str(world_name).strip():
        raise PX4WorldError("world_name 不能为空")

    px4_tree, px4_world = _read_world(px4_default, "PX4 default")
    _, orchard_world = _read_world(orchard, "orchard")
    original_plugins = _plugin_identities(px4_world)

    # 先移除地面，再基于剩余 PX4 model 检查导入名称冲突。
    removed = 0
    for model in list(px4_world.findall("model")):
        if _model_name(model) == "ground_plane":
            px4_world.remove(model)
            removed += 1

    px4_names = _model_names(px4_world)
    _check_unique_names(px4_names, "PX4 default（移除 ground_plane 后）")
    px4_name_set = set(px4_names)

    orchard_names = _model_names(orchard_world)
    source_block_count = _count_prefix(orchard_names, "block_")
    source_obstacle_count = _count_prefix(orchard_names, "obstacle_")

    selected = [
        model for model in orchard_world.findall("model")
        if _is_imported_model(_model_name(model), exclude_blocks=exclude_blocks)
    ]
    selected_names = [_model_name(model) for model in selected]
    if not any(name == "terrain" for name in selected_names):
        raise PX4WorldError("orchard 中未找到名为 terrain 的必需 model")
    _check_unique_names(selected_names, "待导入的 orchard model")

    collisions = sorted(set(selected_names).intersection(px4_name_set))
    if collisions:
        raise PX4WorldError(
            "orchard model 与 PX4 default 现有 model 同名，拒绝静默覆盖："
            + ", ".join(collisions)
        )

    # 在追加前记录 PX4 专属配置数量，输出校验时防止误复制/误删除。
    px4_only_counts = {tag: len(px4_world.findall(tag)) for tag in PX4_ONLY_TAGS}

    for model in selected:
        px4_world.append(copy.deepcopy(model))

    root = px4_tree.getroot()
    root.set("version", SDF_VERSION)
    px4_world.set("name", str(world_name))

    original_plugins, output_plugins = _validate_plugins(
        original_plugins, px4_world
    )

    for tag, expected in px4_only_counts.items():
        actual = len(px4_world.findall(tag))
        if actual != expected:
            raise PX4WorldError(
                f"PX4 专属元素 <{tag}> 数量发生变化：{expected} -> {actual}"
            )
    if not px4_world.findall("physics"):
        raise PX4WorldError("PX4 default 缺少 <physics>")

    output_names = _model_names(px4_world)
    output_name_set = set(output_names)
    missing_imported = [name for name in selected_names if name not in output_name_set]
    if missing_imported:
        raise PX4WorldError("合并后缺少已选 model：" + ", ".join(missing_imported))

    output_block_count = _count_prefix(output_names, "block_")
    output_obstacle_count = _count_prefix(output_names, "obstacle_")
    if not exclude_blocks:
        # PX4 default 正常没有 block_*/obstacle_*；若存在额外同名前缀模型，
        # 也会在这里显式失败，避免输出数量与 orchard 输入不一致。
        if output_block_count != source_block_count:
            raise PX4WorldError(
                "合并后 block 数量与 orchard 不一致："
                f"输入 {source_block_count}，输出 {output_block_count}"
            )
        if output_obstacle_count != source_obstacle_count:
            raise PX4WorldError(
                "合并后 obstacle 数量与 orchard 不一致："
                f"输入 {source_obstacle_count}，输出 {output_obstacle_count}"
            )

    terrain_count = sum(name == "terrain" for name in output_names)
    if terrain_count < 1:
        raise PX4WorldError("合并后至少需要一个 terrain model")

    validation = {
        "xml_parsed_after_serialization": False,  # 写文件前由序列化流程更新
        "required_plugins_present": True,
        "all_px4_plugins_preserved": True,
        "px4_plugin_count": len(original_plugins),
        "output_plugin_count": len(output_plugins),
        "px4_only_elements_preserved": True,
        "terrain_present": True,
        "block_count_matches_orchard": (
            output_block_count == source_block_count if not exclude_blocks else None
        ),
        "obstacle_count_matches_orchard": (
            output_obstacle_count == source_obstacle_count if not exclude_blocks else None
        ),
        "poses_preserved_verbatim": True,
    }

    return MergedWorld(
        tree=px4_tree,
        imported_names=selected_names,
        terrain_count=terrain_count,
        source_block_count=source_block_count,
        source_obstacle_count=source_obstacle_count,
        ground_planes_removed=removed,
        px4_retained_model_count=len(px4_names),
        validation=validation,
    )


def _serialize_sdf(tree: ET.ElementTree) -> bytes:
    """生成 UTF-8、LF、末尾带换行的 SDF 字节，并重新解析验证 XML。"""
    ET.indent(tree, space="  ")
    payload = ET.tostring(
        tree.getroot(), encoding="utf-8", xml_declaration=True,
        short_empty_elements=True,
    )
    payload = payload.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    if not payload.endswith(b"\n"):
        payload += b"\n"
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise PX4WorldError(f"合并后的 SDF 不是合法 XML：{exc}") from exc
    if root.tag != "sdf" or root.get("version") != SDF_VERSION:
        raise PX4WorldError("合并输出的根元素或 SDF 版本不正确")
    return payload


def _check_output_location(orchard: Path, output: Path) -> None:
    """强制 output 与 orchard 同目录，避免相对 URI 失效。"""
    orchard_resolved = orchard.resolve()
    output_resolved = output.resolve()
    if output_resolved.parent != orchard_resolved.parent:
        raise PX4WorldError(
            "output 必须与 orchard.sdf 位于同一目录（当前实现不重写相对 URI）："
            f"orchard 目录={orchard_resolved.parent}，output 目录={output_resolved.parent}"
        )
    if output_resolved == orchard_resolved:
        raise PX4WorldError("output 不能覆盖输入 orchard.sdf")


def merge_worlds(
    px4_default: str | Path,
    orchard: str | Path,
    output: str | Path,
    *,
    world_name: str = DEFAULT_WORLD_NAME,
    exclude_blocks: bool = False,
) -> dict:
    """写合并 SDF 与 manifest，并返回 manifest 字典。

    异常：
        PX4WorldError：目录、世界结构、重名或数量校验失败；
        SDFError：orchard 中任一 ``<uri>`` 指向的本地资产缺失；
        OSError：输入读取或输出写入失败。
    """
    default_path = Path(px4_default)
    orchard_path = Path(orchard)
    output_path = Path(output)
    _check_output_location(orchard_path, output_path)
    if output_path.resolve() == default_path.resolve():
        raise PX4WorldError("output 不能覆盖输入 px4_default")

    default_hash = sha256_file(default_path)
    orchard_hash = sha256_file(orchard_path)

    # 在写输出前验证 orchard 的全部 URI；相对路径以 orchard.sdf 所在目录解析。
    # 即使 --exclude-blocks，也不静默忽略输入中已经损坏的资产引用。
    resolved_assets = validate_sdf_assets(orchard_path)

    merged = build_merged_world(
        default_path,
        orchard_path,
        world_name=world_name,
        exclude_blocks=exclude_blocks,
    )
    payload = _serialize_sdf(merged.tree)
    merged.validation["xml_parsed_after_serialization"] = True
    output_path.write_bytes(payload)
    output_hash = sha256_file(output_path)

    output_world = merged.tree.getroot().find("world")
    output_names = _model_names(output_world)
    output_block_count = _count_prefix(output_names, "block_")
    output_obstacle_count = _count_prefix(output_names, "obstacle_")
    plugin_records = _plugin_identities(output_world)

    manifest = {
        "schema_version": "1.0",
        "tool": "scene.px4_world",
        "px4_version": "v1.15.2",
        "gazebo_version": "Harmonic",
        "world_name": str(world_name),
        "sdf_version": SDF_VERSION,
        "output_sdf": output_path.name,
        "output_sha256": output_hash,
        "input_sha256": {
            "px4_default": default_hash,
            "orchard": orchard_hash,
        },
        "px4_default_sha256": default_hash,
        "orchard_sha256": orchard_hash,
        "inputs": {
            "px4_default": {"file": default_path.name, "sha256": default_hash},
            "orchard": {"file": orchard_path.name, "sha256": orchard_hash},
        },
        "plugins": [filename for filename, _ in plugin_records],
        "plugin_names": [name for _, name in plugin_records],
        "plugin_details": [
            {"filename": filename, "name": name}
            for filename, name in plugin_records
        ],
        "plugin_count": len(plugin_records),
        "model_counts": {
            "terrain": merged.terrain_count,
            "block": output_block_count,
            "obstacle": output_obstacle_count,
            "imported": len(merged.imported_names),
            "px4_retained": merged.px4_retained_model_count,
            "world_total": len(output_names),
        },
        "terrain_count": merged.terrain_count,
        "block_count": output_block_count,
        "obstacle_count": output_obstacle_count,
        "model_count": len(output_names),
        "imported_models": merged.imported_names,
        "ground_plane_removed": merged.ground_planes_removed,
        "exclude_blocks": bool(exclude_blocks),
        "exclude_blocks_note": (
            "true 时只移植 terrain；block_* 与 obstacle_* 均不移植"
        ),
        "data_origin": DATA_ORIGIN,
        "site_status": SITE_STATUS,
        "site_confirmed": False,
        "event_coordinate_registration": "NOT_PERFORMED",
        "origin_registration": "NOT_PERFORMED_MODEL_POSES_PRESERVED",
        "pose_mode": "ORCHARD_POSES_COPIED_VERBATIM_NO_XY_OR_ALTITUDE_REGISTRATION",
        "flight_safety_approved": False,
        "warning": WARNING,
        "validation": {
            **merged.validation,
            "orchard_uris_validated": len(resolved_assets),
            "output_in_orchard_directory": True,
        },
    }

    manifest_path = manifest_path_for(output_path)
    manifest_text = json.dumps(
        manifest, ensure_ascii=False, indent=2, sort_keys=True
    ) + "\n"
    with manifest_path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(manifest_text)
    return manifest


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="以 PX4 default.sdf 为底合并果园 terrain/block/obstacle 模型",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--px4-default", type=Path, required=True,
                        help="PX4 v1.15.2 Gazebo default.sdf")
    parser.add_argument("--orchard", type=Path, required=True,
                        help="果园 orchard.sdf；其相对 URI 以该文件目录为基准")
    parser.add_argument("--output", type=Path, required=True,
                        help="输出 SDF，必须与 --orchard 同目录")
    parser.add_argument("--world-name", default=DEFAULT_WORLD_NAME,
                        help="输出 world 名称")
    parser.add_argument("--exclude-blocks", action="store_true",
                        help="只移植 terrain，不移植 block_* 与 obstacle_*")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：成功返回 0，输入/校验错误返回 2。"""
    args = parse_args(argv)
    try:
        manifest = merge_worlds(
            args.px4_default,
            args.orchard,
            args.output,
            world_name=args.world_name,
            exclude_blocks=args.exclude_blocks,
        )
    except (PX4WorldError, SDFError, OSError) as exc:
        print(f"PX4 世界合并失败：{exc}", file=sys.stderr)
        return 2

    print(json.dumps({
        "output": str(args.output),
        "manifest": str(manifest_path_for(args.output)),
        "world_name": manifest["world_name"],
        "plugin_count": manifest["plugin_count"],
        "model_counts": manifest["model_counts"],
        "exclude_blocks": manifest["exclude_blocks"],
        "output_sha256": manifest["output_sha256"],
        "data_origin": manifest["data_origin"],
        "site_status": manifest["site_status"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
