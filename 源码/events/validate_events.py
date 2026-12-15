#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事件库校验器（阶段一交付物）

校验事件库 JSON 是否符合《芒飞有序_数据模型Schema.md》§3.2 / §6.1 口径，
并核对 manifest 里的 sha256、条数与分类统计。

用法：
    python validate_events.py                     # 默认校验 ./out
    python validate_events.py out/manifest_v1.json
    python validate_events.py out/events_v1_g01_s20261204.json
    python validate_events.py out --json-report out/validate_report.json
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

try:  # 支持 ``python -m events.validate_events`` 与直接执行脚本。
    from .prescription import (
        LEGACY_POLICY,
        action_for_disposal,
        resolve_manifest_dose_version,
        resolve_manifest_policy,
        validate_dose_version,
        validate_policy,
    )
except ImportError:  # pragma: no cover - 直接脚本/文件加载的兼容分支
    _source_root = str(Path(__file__).resolve().parents[1])
    if _source_root not in sys.path:
        sys.path.insert(0, _source_root)
    from events.prescription import (
        LEGACY_POLICY,
        action_for_disposal,
        resolve_manifest_dose_version,
        resolve_manifest_policy,
        validate_dose_version,
        validate_policy,
    )

CATEGORIES = {"PEST", "DISEASE", "GROWTH", "FOREIGN", "FIRE"}
TRUTH = {"REAL", "DECOY"}
DISPOSAL = {"CONFIRMED", "SUSPECTED", "UNKNOWN"}
ACTION = {"SPRAY_UP", "STOP", "RECHECK", "NONE"}
STATUS = {"PENDING", "TRIGGERED", "DISPOSED", "ARCHIVED"}

RE_EVENT_ID = re.compile(r"^EV-\d{8}-\d{4}$")
RE_TREE_ID = re.compile(r"^R\d{2,3}-T\d{2,3}$")
RE_WINDOW = re.compile(r"^\d+(?:\.\d+)?-\d+(?:\.\d+)?$")

REQUIRED_FIELDS = ["event_id", "plot_id", "x", "y", "z", "category", "severity",
                   "truth_label", "trigger_radius_m", "trigger_window",
                   "disposal", "action", "status"]
OPTIONAL_FIELDS = ["tree_id", "evidence_img"]

_FROM_EVENT_FILE = object()


class Checker:
    """收集错误与警告，避免一处失败就中断整个校验。"""

    def __init__(self):
        self.errors = []
        self.warnings = []
        self.event_ids = Counter()

    def error(self, where: str, message: str) -> None:
        self.errors.append(f"{where}: {message}")

    def warn(self, where: str, message: str) -> None:
        self.warnings.append(f"{where}: {message}")


def load_json(path: Path, checker: Checker):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        checker.error(str(path), f"读取失败：{exc}")
        return None


def check_event(event: dict, where: str, config: dict, checker: Checker,
                disposition_policy: str | None = LEGACY_POLICY) -> None:
    if not isinstance(event, dict):
        checker.error(where, "事件不是对象")
        return

    for field in REQUIRED_FIELDS:
        if field not in event:
            checker.error(where, f"缺少必填字段 {field}")
    for field in event:
        if field not in REQUIRED_FIELDS and field not in OPTIONAL_FIELDS:
            checker.warn(where, f"出现未定义字段 {field}")

    event_id = event.get("event_id", "")
    if isinstance(event_id, str):
        if not RE_EVENT_ID.match(event_id):
            checker.error(where, f"event_id 格式错误：{event_id}")
        checker.event_ids[event_id] += 1

    tree_id = event.get("tree_id")
    if tree_id is not None and not (isinstance(tree_id, str) and RE_TREE_ID.match(tree_id)):
        checker.error(where, f"tree_id 格式错误：{tree_id!r}")
    if tree_id is None and event.get("category") in {"PEST", "DISEASE", "GROWTH"}:
        checker.error(where, f"{event.get('category')} 事件必须锚定 tree_id")

    for field in ("x", "y", "z", "trigger_radius_m"):
        value = event.get(field)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            checker.error(where, f"{field} 不是数值：{value!r}")

    width = config.get("width_m", 0)
    height = config.get("height_m", 0)
    config_numbers_ok = all(
        isinstance(v, (int, float)) and not isinstance(v, bool)
        for v in (width, height))
    if width and height and config_numbers_ok:
        x, y = event.get("x"), event.get("y")
        if (isinstance(x, (int, float)) and not isinstance(x, bool)
                and not (0 <= x <= width + 1)):
            checker.error(where, f"x={x} 超出地块范围 0~{width}")
        if (isinstance(y, (int, float)) and not isinstance(y, bool)
                and not (0 <= y <= height + 1)):
            checker.error(where, f"y={y} 超出地块范围 0~{height}")

    severity = event.get("severity")
    if not isinstance(severity, int) or not (1 <= severity <= 5):
        checker.error(where, f"severity 必须为 1~5 的整数：{severity!r}")

    category = event.get("category")
    if category not in CATEGORIES:
        checker.error(where, f"category 非法：{category!r}")

    truth = event.get("truth_label")
    if truth not in TRUTH:
        checker.error(where, f"truth_label 非法：{truth!r}")

    disposal = event.get("disposal")
    if disposal not in DISPOSAL:
        checker.error(where, f"disposal 非法：{disposal!r}")

    action = event.get("action")
    if action not in ACTION:
        checker.error(where, f"action 非法：{action!r}")

    status = event.get("status")
    if status not in STATUS:
        checker.error(where, f"status 非法：{status!r}")

    radius = event.get("trigger_radius_m")
    rmin = config.get("radius_min_m", 15.0)
    rmax = config.get("radius_max_m", 40.0)
    radius_config_ok = all(
        isinstance(v, (int, float)) and not isinstance(v, bool)
        for v in (rmin, rmax))
    if (radius_config_ok and isinstance(radius, (int, float))
            and not isinstance(radius, bool)
            and not (rmin - 0.1 <= radius <= rmax + 0.1)):
        checker.error(where, f"trigger_radius_m={radius} 不在配置区间 {rmin}~{rmax}")

    window = event.get("trigger_window")
    if not (isinstance(window, str) and RE_WINDOW.match(window)):
        checker.error(where, f"trigger_window 格式错误：{window!r}")

    # 按 manifest/事件组声明的策略精确核对安全动作，包含 severity=5 的 STOP 边界。
    if disposition_policy is not None and disposal in DISPOSAL and truth in TRUTH \
            and isinstance(severity, int) and not isinstance(severity, bool) \
            and 1 <= severity <= 5:
        try:
            expected_action = action_for_disposal(
                disposal, severity, truth, disposition_policy)
        except ValueError as exc:
            checker.error(where, str(exc))
        else:
            if action != expected_action:
                checker.error(
                    where,
                    f"按 {disposition_policy}，{disposal}/severity={severity}/{truth} "
                    f"的 action 应为 {expected_action}，实际 {action}")

    if truth == "DECOY" and disposal == "CONFIRMED":
        checker.warn(where, "DECOY 被判 CONFIRMED（误喷缺陷样本，计入虚警专项）")


def check_library(path: Path, checker: Checker, config: dict | None = None,
                  disposition_policy: str | None | object = _FROM_EVENT_FILE,
                  expected_dose_version: str | None = None) -> dict:
    data = load_json(path, checker)
    if data is None:
        return {}
    if not isinstance(data, dict):
        checker.error(str(path), "顶层不是对象")
        return {}

    for field in ("schema_version", "lib_version", "seed", "plot_id", "events"):
        if field not in data:
            checker.error(str(path), f"缺少顶层字段 {field}")
    events = data.get("events")
    if not isinstance(events, list) or not events:
        checker.error(str(path), "events 必须是非空数组")
        return {}

    config = config or {"width_m": 0, "height_m": 0,
                        "radius_min_m": 15.0, "radius_max_m": 40.0}
    if disposition_policy is _FROM_EVENT_FILE:
        # 独立事件文件没有 manifest：新组自带策略；无字段的历史组保持 v1 规则。
        disposition_policy = data.get("disposition_policy", LEGACY_POLICY)
    elif disposition_policy is None:
        # manifest 的非法策略已经报告；这里不得改信事件组或静默跳过动作检查。
        checker.error(str(path), "manifest 策略无效，拒绝按事件组声明继续校验")
        return {}
    elif "disposition_policy" in data and data["disposition_policy"] != disposition_policy:
        checker.error(
            str(path),
            f"事件组 disposition_policy={data['disposition_policy']!r} "
            f"与 manifest={disposition_policy!r} 不一致")
    try:
        validate_policy(disposition_policy)
    except ValueError as exc:
        checker.error(str(path), str(exc))
        return {}
    if "dose_version" in data:
        try:
            validate_dose_version(data["dose_version"])
        except ValueError as exc:
            checker.error(str(path), str(exc))
            return {}
        if expected_dose_version is not None \
                and data["dose_version"] != expected_dose_version:
            checker.error(
                str(path),
                f"事件组 dose_version={data['dose_version']!r} "
                f"与 manifest={expected_dose_version!r} 不一致")
    for index, event in enumerate(events):
        check_event(event, f"{path.name}[{index}]", config, checker,
                    disposition_policy)

    return {
        "file": path.name,
        "lib_version": data.get("lib_version"),
        "seed": data.get("seed"),
        "event_count": len(events),
        "category_counts": dict(Counter(e.get("category") for e in events)),
        "truth_counts": dict(Counter(e.get("truth_label") for e in events)),
        "disposal_counts": dict(Counter(e.get("disposal") for e in events)),
        "action_counts": dict(Counter(e.get("action") for e in events)),
        "radius_min": min((e.get("trigger_radius_m") for e in events
                           if isinstance(e.get("trigger_radius_m"), (int, float))), default=0),
        "radius_max": max((e.get("trigger_radius_m") for e in events
                           if isinstance(e.get("trigger_radius_m"), (int, float))), default=0),
    }


def load_event_generator(checker: Checker, where: str):
    gen_path = Path(__file__).resolve().parent / "gen_events.py"
    try:
        spec = importlib.util.spec_from_file_location(
            "_mango_gen_events_for_validate", gen_path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module
    except Exception as exc:  # 生成器不可导入时不能假装配置已验证
        checker.error(where, f"无法加载事件生成器：{exc}")
        return None


def generator_defaults(module) -> dict:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        args = vars(module.parse_args(["--out", "__validate__"]))
    ignored = {"out", "lib_version", "created_at", "generator_version",
               "_seq", "_write_policy_metadata"}
    defaults = {key: value for key, value in args.items() if key not in ignored}
    # manifest 使用带 _m 的落盘字段名，argparse 使用不带 _m 的参数名。
    defaults["radius_min_m"] = defaults.pop("radius_min")
    defaults["radius_max_m"] = defaults.pop("radius_max")
    return defaults


def strict_config_type_errors(config: dict, defaults: dict,
                              checker: Checker, where: str) -> None:
    """按生成器默认值的类型检查必填配置；None/数字字符串不放行。"""
    integer_keys = {
        "groups", "events_per_group", "clusters", "tree_count", "seed",
        "width_m", "height_m", "row_spacing_m", "tree_spacing_m",
    }
    # width/height/spacing 在 argparse 中是 float，允许 int/float，但不允许 bool。
    float_keys = {
        "count_jitter", "decoy_ratio", "cluster_prob", "cluster_sigma_m",
        "radius_min_m", "radius_max_m", "base_elev_m", "slope_deg",
        "origin_e", "origin_n", "width_m", "height_m",
        "row_spacing_m", "tree_spacing_m",
    }
    string_keys = {"plot_id", "slope_bias", "trigger_window", "date"}
    for key, default in defaults.items():
        if key not in config:
            continue  # 缺键由 required_keys 单独报告
        value = config[key]
        if value is None:
            checker.error(where, f"config.{key} 不能为 null")
            continue
        if key in integer_keys and key not in float_keys:
            if not isinstance(value, int) or isinstance(value, bool):
                checker.error(where, f"config.{key} 必须是整数，实际 {type(value).__name__}")
        elif key in float_keys:
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                checker.error(where, f"config.{key} 必须是数值，实际 {type(value).__name__}")
        elif key in string_keys:
            if not isinstance(value, str) or not value:
                checker.error(where, f"config.{key} 必须是非空字符串")
        elif isinstance(default, list):
            if not isinstance(value, list):
                checker.error(where, f"config.{key} 必须是数组")
        elif isinstance(default, dict):
            if not isinstance(value, dict):
                checker.error(where, f"config.{key} 必须是对象")


def replay_manifest_events(manifest: dict, groups: list, base: Path,
                           module, checker: Checker,
                           disposition_policy: str) -> None:
    """用 manifest 的 config+seed 重新生成每组事件并逐字段比较。

    这能发现“只改 manifest 配置/计数但保留文件哈希”的篡改；旧 v1 使用
    generator_version=1.0.0 的配置结构，事件生成算法保持不变。
    """
    config = manifest.get("config", {})
    version = manifest.get("generator_version")
    defaults = generator_defaults(module)
    cli_map = {
        "plot_id": "--plot-id", "groups": "--groups",
        "events_per_group": "--events-per-group", "count_jitter": "--count-jitter",
        "decoy_ratio": "--decoy-ratio", "clusters": "--clusters",
        "cluster_prob": "--cluster-prob", "cluster_sigma_m": "--cluster-sigma-m",
        "slope_bias": "--slope-bias", "radius_min_m": "--radius-min",
        "radius_max_m": "--radius-max", "radius_min": "--radius-min",
        "radius_max": "--radius-max", "width_m": "--width-m",
        "height_m": "--height-m", "row_spacing_m": "--row-spacing-m",
        "tree_spacing_m": "--tree-spacing-m", "tree_count": "--tree-count",
        "base_elev_m": "--base-elev-m", "slope_deg": "--slope-deg",
        "origin_e": "--origin-e", "origin_n": "--origin-n",
        "trigger_window": "--trigger-window", "seed": "--seed", "date": "--date",
    }
    argv = ["--out", "__replay__", "--lib-version", str(manifest.get("lib_version", "v1")),
            "--generator-version", str(version or "1.0.0"),
            "--disposition-policy", disposition_policy]
    if "dose_version" in config:
        argv.extend(["--dose-version", str(config["dose_version"])])
    for key, flag in cli_map.items():
        if key in config:
            # null 不得被静默跳过并回落到默认值；严格类型检查已记录错误，
            # 这里保留 null 让 argparse 失败并停止重放。
            argv.extend([flag, str(config[key])])
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            args = module.parse_args(argv)
    except SystemExit:
        checker.error("manifest.config", "存在非法参数值，无法重放事件生成")
        return
    except Exception as exc:
        checker.error("manifest.config", f"重放参数解析失败：{exc}")
        return

    if config.get("category_weights") != dict(zip(module.CATEGORIES, module.CATEGORY_WEIGHTS)):
        checker.error("manifest.config", "category_weights 与生成器不一致")
    if config.get("decoy_types") != module.DECOY_TYPES:
        checker.error("manifest.config", "decoy_types 与生成器不一致")

    for index, group in enumerate(groups):
        if not isinstance(group, dict):
            continue
        file_path = base / str(group.get("file", ""))
        if not file_path.is_file():
            continue
        data = load_json(file_path, checker)
        if not isinstance(data, dict):
            continue
        try:
            expected_events, _ = module.generate_group(index, args)
        except Exception as exc:
            checker.error(file_path.name, f"按配置重放失败：{exc}")
            continue
        if data.get("events") != expected_events:
            checker.error(
                file_path.name,
                "事件内容无法由 config+seed 重放：配置被篡改、生成器版本不一致或事件被修改")


def check_manifest(manifest_path: Path, checker: Checker) -> list:
    manifest = load_json(manifest_path, checker)
    if manifest is None:
        return []
    if not isinstance(manifest, dict):
        checker.error(manifest_path.name, "manifest 顶层必须是对象")
        return []
    base = manifest_path.parent
    config = manifest.get("config", {})
    if not isinstance(config, dict):
        checker.error(manifest_path.name, "manifest.config 必须是对象")
        config = {}
    generator_version = manifest.get("generator_version")
    try:
        disposition_policy = resolve_manifest_policy(generator_version, config)
    except ValueError as exc:
        disposition_policy = None
        checker.error(manifest_path.name, f"config.disposition_policy：{exc}")
    dose_version = None
    try:
        dose_version = resolve_manifest_dose_version(generator_version, config)
    except ValueError as exc:
        checker.error(manifest_path.name, f"config.dose_version：{exc}")
    generator = load_event_generator(checker, manifest_path.name)
    required_keys = set(generator_defaults(generator)) if generator else set()
    if generator is not None and generator_version == "1.0.0" \
            and "disposition_policy" not in config:
        required_keys.discard("disposition_policy")  # 旧 v1 可缺省并回退旧规则
    if generator is not None and generator_version == "1.0.0" \
            and "dose_version" not in config:
        required_keys.discard("dose_version")
    if generator is not None and generator_version == "1.0.0":
        required_keys.discard("tree_count")  # 旧 v1 的兼容字段集
    if required_keys:
        missing_keys = sorted(required_keys - set(config))
        if missing_keys:
            checker.error(manifest_path.name, f"config 缺少复现字段：{missing_keys}")
        strict_config_type_errors(
            config, generator_defaults(generator), checker, manifest_path.name)
    groups = manifest.get("groups")
    if not isinstance(groups, list) or not groups:
        checker.error(manifest_path.name, "manifest groups 必须是非空数组")
        return []

    expected_groups = config.get("groups")
    groups_count_valid = (
        isinstance(expected_groups, int) and not isinstance(expected_groups, bool))
    if expected_groups is not None and not groups_count_valid:
        checker.error(manifest_path.name, "config.groups 必须是整数")
    if groups_count_valid and len(groups) != expected_groups:
        checker.error(manifest_path.name,
                      f"groups 数量 {len(groups)} 与 config.groups={expected_groups} 不一致")

    expected_seed = config.get("seed")
    sequence_complete = expected_groups is None or len(groups) == expected_groups
    seed_is_number = isinstance(expected_seed, int) and not isinstance(expected_seed, bool)
    if expected_seed is not None and not seed_is_number:
        checker.error(manifest_path.name, "config.seed 必须是整数")
    for index, group in enumerate(groups):
        if not isinstance(group, dict):
            checker.error(manifest_path.name, f"groups[{index}] 不是对象")
            continue
        if sequence_complete and seed_is_number and group.get("seed") != expected_seed + index * 7919:
            checker.error(group.get("file", f"groups[{index}]"), "组 seed 与基础 seed/序号不一致")

    manifest_version = manifest.get("lib_version")
    if not isinstance(manifest_version, str) or not manifest_version:
        checker.error(manifest_path.name, "manifest.lib_version 缺失")

    summaries = []
    seen_files = set()
    for group in groups:
        if not isinstance(group, dict):
            continue
        file_name = group.get("file", "")
        if file_name in seen_files:
            checker.error(manifest_path.name, f"重复登记事件文件：{file_name}")
        seen_files.add(file_name)
        file_path = base / file_name
        if not file_path.is_file():
            checker.error(str(file_path), "manifest 登记的文件不存在")
            continue

        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
        if digest != group.get("sha256"):
            checker.error(file_path.name, "sha256 与 manifest 不一致（文件被改动）")

        # 用 manifest 的地块参数与策略复检坐标、半径和动作；
        # 组内若另带策略/剂量字段，则必须与 manifest 一致。
        summary = check_library(
            file_path, checker, config, disposition_policy,
            expected_dose_version=dose_version)
        if not summary:
            continue

        if manifest_version and summary.get("lib_version") != manifest_version:
            checker.error(file_path.name,
                          f"lib_version={summary.get('lib_version')} 与 manifest={manifest_version} 不一致")
        if group.get("seed") is not None and summary.get("seed") != group.get("seed"):
            checker.error(file_path.name, "事件库 seed 与 manifest 登记不一致")
        if summary["event_count"] != group.get("event_count"):
            checker.error(file_path.name, "事件条数与 manifest 不一致")
        expected_categories = group.get("category_counts")
        expected_truths = group.get("truth_counts")
        if not isinstance(expected_categories, dict) or set(expected_categories) != CATEGORIES:
            checker.error(file_path.name, "group.category_counts 必须覆盖五类事件")
        else:
            for category, count in expected_categories.items():
                if summary["category_counts"].get(category, 0) != count:
                    checker.error(file_path.name, f"分类计数不一致：{category}")
        if not isinstance(expected_truths, dict) or set(expected_truths) != TRUTH:
            checker.error(file_path.name, "group.truth_counts 必须包含 REAL/DECOY")
        else:
            for truth, count in expected_truths.items():
                if summary["truth_counts"].get(truth, 0) != count:
                    checker.error(file_path.name, f"真伪计数不一致：{truth}")
        summaries.append(summary)

    if generator is not None and all(isinstance(g, dict) for g in groups):
        replay_manifest_events(
            manifest, groups, base, generator, checker, disposition_policy)

    totals = manifest.get("totals")
    if not isinstance(totals, dict):
        checker.error(manifest_path.name, "manifest 缺少 totals 对象")
    else:
        actual_events = sum(summary["event_count"] for summary in summaries)
        if totals.get("events") != actual_events:
            checker.error(manifest_path.name,
                          f"totals.events={totals.get('events')} 与可读组合计 {actual_events} 不一致")
        if not isinstance(totals.get("groups"), int) or isinstance(totals.get("groups"), bool):
            checker.error(manifest_path.name, "totals.groups 必须是整数")
        elif totals.get("groups") != len(groups):
            checker.error(manifest_path.name, "totals.groups 与 groups 数量不一致")
        for field, counter_key, allowed_keys in (
                ("category_counts", "category_counts", CATEGORIES),
                ("truth_counts", "truth_counts", TRUTH)):
            expected = totals.get(field)
            if not isinstance(expected, dict):
                checker.error(manifest_path.name, f"totals.{field} 缺失或不是对象")
                continue
            if set(expected) != allowed_keys:
                checker.error(manifest_path.name, f"totals.{field} 分类键不完整或含未知键")
            actual = Counter()
            for summary in summaries:
                actual.update(summary.get(counter_key, {}))
            for key, value in expected.items():
                if actual.get(key, 0) != value:
                    checker.error(manifest_path.name,
                                  f"totals.{field}.{key}={value} 与实际 {actual.get(key, 0)} 不一致")
            for key in actual.keys() - expected.keys():
                checker.error(manifest_path.name, f"totals.{field} 缺少分类 {key}")

    return summaries


def discover_targets(args) -> list:
    targets = [Path(p) for p in args.paths]
    if targets:
        return targets
    script_dir = Path(__file__).resolve().parent
    default_dir = script_dir / "out"
    return [default_dir]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="校验事件库 JSON 与 manifest")
    parser.add_argument("paths", nargs="*", help="manifest / 事件库 JSON / 目录")
    parser.add_argument("--json-report", type=Path, default=None, help="输出机器可读报告")
    args = parser.parse_args(argv)

    checker = Checker()
    summaries = []
    labels = []

    for target in discover_targets(args):
        if target.is_dir():
            files = sorted(target.glob("events_*.json"))
            if not files:
                checker.error(str(target), "目录下没有 events_*.json")
            labels.append(str(target))
            manifest_files = sorted(target.glob("manifest_*.json"))
            if manifest_files:
                # 有 manifest 时以其登记为准：额外事件文件可能是未入库/未登记数据，
                # 单独全量校验会漏掉“未登记”这一完整性问题。
                if len(manifest_files) > 1:
                    checker.error(str(target), "目录含多个 manifest，请逐个指定以避免口径混淆")
                for manifest_path in manifest_files:
                    summaries.extend(check_manifest(manifest_path, checker))
                registered = set()
                for manifest_path in manifest_files:
                    manifest_data = load_json(manifest_path, checker)
                    if not isinstance(manifest_data, dict):
                        continue
                    manifest_groups = manifest_data.get("groups")
                    if not isinstance(manifest_groups, list):
                        continue
                    registered.update(
                        str(group.get("file", ""))
                        for group in manifest_groups
                        if isinstance(group, dict)
                    )
                for file_path in files:
                    if file_path.name not in registered:
                        checker.error(file_path.name, "事件文件未登记在 manifest 中")
            else:
                for file_path in files:
                    summaries.append(check_library(file_path, checker))
        elif target.name.startswith("manifest_"):
            summaries.extend(check_manifest(target, checker))
            labels.append(str(target))
            # 显式 manifest 也检查同目录未登记文件，避免 README 常用调用方式绕过。
            try:
                manifest_data = load_json(target, checker)
                if isinstance(manifest_data, dict) and isinstance(manifest_data.get("groups"), list):
                    registered = {
                        str(group.get("file", ""))
                        for group in manifest_data["groups"]
                        if isinstance(group, dict)
                    }
                    for file_path in sorted(target.parent.glob("events_*.json")):
                        if file_path.name not in registered:
                            checker.error(file_path.name, "事件文件未登记在 manifest 中")
            except OSError:
                pass
        elif target.is_file():
            summaries.append(check_library(target, checker))
            labels.append(str(target))
        else:
            checker.error(str(target), "路径不存在")

    duplicates = {eid: n for eid, n in checker.event_ids.items() if n > 1}
    if duplicates:
        checker.errors.append(
            f"event_id 重复 {len(duplicates)} 个：{list(duplicates)[:5]}")

    if summaries:
        total = sum(s.get("event_count", 0) for s in summaries)
        category_total = Counter()
        truth_total = Counter()
        disposal_total = Counter()
        action_total = Counter()
        for summary in summaries:
            category_total.update(summary.get("category_counts", {}))
            truth_total.update(summary.get("truth_counts", {}))
            disposal_total.update(summary.get("disposal_counts", {}))
            action_total.update(summary.get("action_counts", {}))

        print("=" * 60)
        print(f"校验对象：{', '.join(labels)}")
        print(f"文件数：{len(summaries)}    事件总数：{total}")
        print(f"分类：{dict(category_total)}")
        print(f"真伪：{dict(truth_total)}")
        print(f"处置：{dict(disposal_total)}")
        print(f"动作：{dict(action_total)}")
        print("=" * 60)

        if args.json_report:
            report = {
                "targets": labels,
                "files": summaries,
                "totals": {
                    "files": len(summaries),
                    "events": total,
                    "category_counts": dict(category_total),
                    "truth_counts": dict(truth_total),
                    "disposal_counts": dict(disposal_total),
                    "action_counts": dict(action_total),
                },
                "errors": checker.errors,
                "warnings": checker.warnings,
                "duplicate_event_ids": duplicates,
            }
            args.json_report.parent.mkdir(parents=True, exist_ok=True)
            args.json_report.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"报告：{args.json_report}")

    for message in checker.errors:
        print(f"[ERROR] {message}")
    for message in checker.warnings[:20]:
        print(f"[WARN ] {message}")
    if len(checker.warnings) > 20:
        print(f"[WARN ] 其余 {len(checker.warnings) - 20} 条警告略")

    if checker.errors:
        print(f"\n未通过：{len(checker.errors)} 个错误")
        return 1
    print(f"\n通过：{len(checker.warnings)} 条警告（不影响验收）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
