#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事件距离触发与 event_id 去重的纯函数。

不导入 rclpy，便于在 Windows 上离线测试。坐标沿用注入器现有 PoseStamped
约定（x/y）；本模块不负责 NED/ENU 转换，也不改变事件 JSON 格式。
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Sequence, Set, Tuple

Event = Dict[str, Any]


def event_distance_xy(event: Event, x: float, y: float) -> float:
    """事件与当前位置的二维欧氏距离；缺少字段时抛出可读异常。"""
    try:
        ex = float(event["x"])
        ey = float(event["y"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"事件 {event.get('event_id')!r} 的 x/y 无效") from exc
    dx = ex - float(x)
    dy = ey - float(y)
    if not (math.isfinite(dx) and math.isfinite(dy)):
        raise ValueError(f"事件 {event.get('event_id')!r} 或当前位置含非有限坐标")
    return math.hypot(dx, dy)


def collect_distance_triggers(
    pending_events: Sequence[Event],
    x: float,
    y: float,
    triggered_ids: Iterable[Any] = (),
) -> Tuple[List[Event], List[Event], Set[Any]]:
    """按原顺序选出进入半径的事件，并返回剩余队列和新增 ID。

    返回 ``(hit, remaining, newly_triggered_ids)``，不修改输入列表或事件。

    语义：
    - ``distance <= trigger_radius_m`` 即命中，包含恰好位于边界；
    - 未命中事件进入 ``remaining``，供下一位姿继续判断；
    - 已在 ``triggered_ids`` 中的 event_id 不再返回，并从待触发队列清除；
    - 同一批中重复 event_id 最多返回一次，其余重复项被清除；
    - 不同 event_id 即使坐标相同也分别返回，保持原注入器行为。
    """
    seen: Set[Any] = set(triggered_ids)
    hit: List[Event] = []
    remaining: List[Event] = []
    newly: Set[Any] = set()

    for event in pending_events:
        if "event_id" not in event:
            raise ValueError("事件缺少 event_id，无法安全去重")
        event_id = event["event_id"]
        try:
            already_seen = event_id in seen
        except TypeError as exc:
            raise ValueError(f"event_id 必须可哈希：{event_id!r}") from exc
        if already_seen:
            continue

        try:
            radius = float(event["trigger_radius_m"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"事件 {event_id!r} 的 trigger_radius_m 无效") from exc
        if not math.isfinite(radius) or radius < 0:
            raise ValueError(f"事件 {event_id!r} 的 trigger_radius_m 必须是非负有限数")

        if event_distance_xy(event, x, y) <= radius:
            hit.append(event)
            seen.add(event_id)
            newly.add(event_id)
        else:
            remaining.append(event)

    return hit, remaining, newly
