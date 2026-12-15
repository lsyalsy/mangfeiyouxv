#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事件处置到动作/剂量因子的纯 Python 映射。

``v1_recheck`` 仅用于复现旧归档；新生成数据默认使用
``suspected_spray15``。本模块不依赖 ROS、数据库或文件系统。

剂量因子是相对于基准喷量的倍数：1.15 为 +15%，1.40 为 +40%，
0.0 为停喷；``RECHECK`` 没有自动喷施剂量，必须用 ``None`` 表示，
不能写成 1.0 或 0.0 来暗示已经执行喷施。
"""

from __future__ import annotations

from dataclasses import dataclass

LEGACY_POLICY = "v1_recheck"
SUSPECTED_SPRAY15_POLICY = "suspected_spray15"
DISPOSITION_POLICIES = (LEGACY_POLICY, SUSPECTED_SPRAY15_POLICY)
DEFAULT_DISPOSITION_POLICY = SUSPECTED_SPRAY15_POLICY
V1_GENERATOR_VERSION = "1.0.0"

DOSE_VERSION = "dose-v1"
SUPPORTED_DOSE_VERSIONS = (DOSE_VERSION,)

DISPOSALS = {"CONFIRMED", "SUSPECTED", "UNKNOWN"}
TRUTH_LABELS = {"REAL", "DECOY"}


@dataclass(frozen=True)
class Prescription:
    """一条事件的处置处方；``dose_factor=None`` 表示不自动喷施。"""

    action: str
    dose_factor: float | None
    requires_recheck: bool

    @property
    def automatic_spray(self) -> bool:
        """是否包含实际喷施动作（停喷和复检均为 False）。"""
        return self.dose_factor is not None and self.dose_factor > 0.0


def validate_policy(policy: object) -> str:
    if not isinstance(policy, str) or policy not in DISPOSITION_POLICIES:
        raise ValueError(
            f"非法 disposition_policy={policy!r}；可选值：{list(DISPOSITION_POLICIES)}"
        )
    return policy


def validate_dose_version(dose_version: object) -> str:
    if not isinstance(dose_version, str) or dose_version not in SUPPORTED_DOSE_VERSIONS:
        raise ValueError(
            f"非法 dose_version={dose_version!r}；可选值：{list(SUPPORTED_DOSE_VERSIONS)}"
        )
    return dose_version


def _validate_event_inputs(disposal: object, severity: object,
                           truth_label: object) -> None:
    if not isinstance(disposal, str) or disposal not in DISPOSALS:
        raise ValueError(f"非法 disposal={disposal!r}")
    if (not isinstance(severity, int) or isinstance(severity, bool)
            or not 1 <= severity <= 5):
        raise ValueError(f"severity 必须为 1~5 的整数，实际为 {severity!r}")
    if not isinstance(truth_label, str) or truth_label not in TRUTH_LABELS:
        raise ValueError(f"非法 truth_label={truth_label!r}")


def _legacy_metadata_omitted(generator_version: object, config: dict) -> bool:
    return (generator_version == V1_GENERATOR_VERSION
            and "disposition_policy" not in config
            and "dose_version" not in config)


def resolve_manifest_policy(generator_version: object, config: object) -> str:
    """解析 manifest 策略；仅完整缺省新字段的旧 v1 可回退旧规则。"""
    if not isinstance(config, dict):
        raise ValueError("manifest.config 必须是对象")
    if "disposition_policy" not in config:
        if _legacy_metadata_omitted(generator_version, config):
            return LEGACY_POLICY
        raise ValueError("manifest.config 缺少 disposition_policy")
    return validate_policy(config["disposition_policy"])


def resolve_manifest_dose_version(generator_version: object,
                                  config: object) -> str | None:
    """新 manifest 必须标明剂量版本；完整旧 v1 缺省时返回 None。"""
    if not isinstance(config, dict):
        raise ValueError("manifest.config 必须是对象")
    if "dose_version" not in config:
        if _legacy_metadata_omitted(generator_version, config):
            return None
        raise ValueError("manifest.config 缺少 dose_version")
    return validate_dose_version(config["dose_version"])


def action_for_disposal(disposal: str, severity: int, truth_label: str,
                        policy: str = DEFAULT_DISPOSITION_POLICY) -> str:
    """按策略返回动作；任何非法枚举、严重度或策略均抛出 ValueError。"""
    _validate_event_inputs(disposal, severity, truth_label)
    validate_policy(policy)

    if disposal == "UNKNOWN":
        return "RECHECK"
    if disposal == "SUSPECTED":
        return "RECHECK" if policy == LEGACY_POLICY else "SPRAY_UP"
    if severity >= 5 and truth_label == "REAL":
        return "STOP"
    return "SPRAY_UP"


def prescribe(disposal: str, severity: int, truth_label: str,
              policy: str = DEFAULT_DISPOSITION_POLICY,
              dose_version: str = DOSE_VERSION) -> Prescription:
    """返回动作及对应剂量因子，不把 RECHECK 伪装成自动增量。"""
    _validate_event_inputs(disposal, severity, truth_label)
    validate_policy(policy)
    validate_dose_version(dose_version)
    action = action_for_disposal(disposal, severity, truth_label, policy)

    if action == "RECHECK":
        return Prescription(action=action, dose_factor=None, requires_recheck=True)
    if action == "STOP":
        return Prescription(action=action, dose_factor=0.0, requires_recheck=False)
    if disposal == "SUSPECTED":
        factor = 1.15
    elif disposal == "CONFIRMED":
        factor = 1.40
    else:  # 防御未来新增枚举，绝不静默使用默认喷量。
        raise ValueError(f"动作 {action} 缺少 disposal={disposal!r} 的剂量映射")
    return Prescription(action=action, dose_factor=factor, requires_recheck=False)


def dose_factor_for_disposal(disposal: str, severity: int, truth_label: str,
                             policy: str = DEFAULT_DISPOSITION_POLICY) -> float | None:
    """便捷封装：返回剂量因子，RECHECK 为 None，STOP 为 0.0。"""
    return prescribe(disposal, severity, truth_label, policy).dose_factor
