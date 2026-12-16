#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最小集中式机队任务认领与交叉冲突检测。

只做确定性几何/资源协调，不做全局最优或 MAPPO 声称；不直接发送飞控命令。
坐标统一为 home-relative NED 米，高度 z 为负值（PX4 NED）。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
import time
import uuid


class SchedulerError(ValueError):
    pass


@dataclass(frozen=True)
class MissionTask:
    task_id: str
    zone_id: str
    points: tuple[tuple[float, float, float], ...]
    required_drone: str | None = None

    def __post_init__(self):
        if not self.task_id or not self.zone_id:
            raise SchedulerError("task_id/zone_id 不能为空")
        if len(self.points) < 2:
            raise SchedulerError("任务至少需要两个点")
        for point in self.points:
            if len(point) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v)
                                          for v in point):
                raise SchedulerError("任务点必须是有限 NED 三元组")


@dataclass
class Assignment:
    task_id: str
    drone_id: str
    zone_id: str
    altitude_layer: int
    status: str = "ASSIGNED"
    reason: str = ""
    claimed_at: float = field(default_factory=time.time)


def claim_tasks(tasks, drones, existing_claims=None, now=None):
    """按 task_id 幂等去重；同区优先，不重复分配已被认领任务。

    drones: [{"drone_id","zone_id","available"}]；existing_claims 为 Assignment/dict。
    返回 (assignments, decisions)，不修改 tasks 或既有 claims。
    """
    now = time.time() if now is None else now
    claims = {}
    decisions = []
    for claim in existing_claims or []:
        row = asdict(claim) if isinstance(claim, Assignment) else dict(claim)
        claims[row["task_id"]] = row
    drone_zone = {d["drone_id"]: d.get("zone_id") for d in drones}
    available = {d["drone_id"] for d in drones if d.get("available", True)}
    assigned_drones = {row["drone_id"] for row in claims.values()
                       if row.get("status") in {"ASSIGNED", "WAIT", "IN_PROGRESS"}}
    for task in tasks:
        if task.task_id in claims:
            decisions.append({"task_id": task.task_id, "decision": "DEDUPLICATED",
                              "reason": "任务已被认领，不重复分配",
                              "drone_id": claims[task.task_id]["drone_id"]})
            continue
        candidates = [d for d in drones if d["drone_id"] in available - assigned_drones
                      and (task.required_drone in (None, d["drone_id"]))]
        if not candidates:
            decisions.append({"task_id": task.task_id, "decision": "QUEUED",
                              "reason": "无空闲且满足指定关系的飞机"})
            continue
        same_zone = [d for d in candidates if d.get("zone_id") == task.zone_id]
        chosen = (same_zone or candidates)[0]
        layer = {"Z1": 0, "Z2": 1, "Z3": 2, "Z4": 3}.get(task.zone_id, 0)
        assignment = Assignment(task.task_id, chosen["drone_id"], task.zone_id,
                                 altitude_layer=layer,
                                 reason="同区空闲机优先" if same_zone else "跨区空闲机",
                                 claimed_at=now)
        claims[task.task_id] = asdict(assignment)
        assigned_drones.add(chosen["drone_id"])
        decisions.append({"task_id": task.task_id, "decision": "ASSIGNED",
                          "drone_id": chosen["drone_id"],
                          "altitude_layer": layer, "reason": assignment.reason})
    return list(claims.values()), decisions


def _segment_distance_2d(a, b, c, d):
    """两水平线段的最短距离；返回 (distance, t_a, t_b)。"""
    ax, ay = a[0], a[1]
    bx, by = b[0], b[1]
    cx, cy = c[0], c[1]
    dx, dy = d[0], d[1]
    ux, uy = bx - ax, by - ay
    vx, vy = dx - cx, dy - cy
    wx, wy = ax - cx, ay - cy
    a_len = ux * ux + uy * uy
    e_len = vx * vx + vy * vy
    b_dot = ux * vx + uy * vy
    c_dot = ux * wx + uy * wy
    d_dot = vx * wx + vy * wy
    denominator = a_len * e_len - b_dot * b_dot
    if denominator > 1e-12:
        t = max(0.0, min(1.0, (b_dot * d_dot - c_dot * e_len) / denominator))
    else:
        t = 0.0
    s = (b_dot * t + d_dot) / e_len if e_len > 1e-12 else 0.0
    if s < 0:
        s = 0.0
        t = max(0.0, min(1.0, -c_dot / a_len)) if a_len > 1e-12 else 0.0
    elif s > 1:
        s = 1.0
        t = max(0.0, min(1.0, (b_dot - c_dot) / a_len)) if a_len > 1e-12 else 0.0
    px, py = ax + ux * t, ay + uy * t
    qx, qy = cx + vx * s, cy + vy * s
    return math.hypot(px - qx, py - qy), t, s


def detect_route_conflicts(routes, min_separation_m=3.0,
                           vertical_layer_separation_m=5.0):
    """检测水平交叉/间隔不足；高度层差足够时判为已分层。

    routes: [{"drone_id","task_id","points"}]。返回逐对可解释冲突列表。
    """
    conflicts = []
    for i, first in enumerate(routes):
        for second in routes[i + 1:]:
            min_distance = math.inf
            location = None
            for a, b in zip(first["points"], first["points"][1:]):
                for c, d in zip(second["points"], second["points"][1:]):
                    distance, ta, tb = _segment_distance_2d(a, b, c, d)
                    if distance < min_distance:
                        min_distance = distance
                        location = [a[0] + (b[0] - a[0]) * ta,
                                    a[1] + (b[1] - a[1]) * tb]
            z1 = sum(p[2] for p in first["points"]) / len(first["points"])
            z2 = sum(p[2] for p in second["points"]) / len(second["points"])
            vertical_gap = abs(z1 - z2)
            if min_distance < min_separation_m and vertical_gap < vertical_layer_separation_m:
                conflicts.append({
                    "conflict_id": f"{first['drone_id']}|{second['drone_id']}",
                    "drones": [first["drone_id"], second["drone_id"]],
                    "task_ids": [first.get("task_id"), second.get("task_id")],
                    "min_horizontal_m": round(min_distance, 4),
                    "mean_vertical_gap_m": round(vertical_gap, 4),
                    "location_ned": [round(v, 3) for v in location] if location else None,
                    "decision": "WAIT_OR_CHANGE_LAYER",
                    "reason": "水平间隔不足且高度层未隔离",
                })
    return conflicts


def resolve_conflicts(conflicts, assignments, layer_step_m=5.0):
    """每对冲突让后领取的飞机等待，或升高一个明确高度层。

    默认先尝试分层；调用方若选择等待，可把策略设为 wait。仅生成决策，不执行。
    """
    decisions = []
    assignment_by_drone = {row["drone_id"]: row for row in assignments}
    for conflict in conflicts:
        later = conflict["drones"][1]
        assignment = assignment_by_drone.get(later)
        if assignment is None:
            decisions.append({"drone_id": later, "action": "WAIT",
                              "reason": "缺少高度层分配，先等待"})
            continue
        current_layer = int(assignment.get("altitude_layer", 0))
        new_layer = current_layer + 1
        decisions.append({
            "drone_id": later, "action": "CHANGE_LAYER_OR_WAIT",
            "from_layer": current_layer, "to_layer": new_layer,
            "vertical_offset_m": new_layer * layer_step_m,
            "conflict_id": conflict["conflict_id"],
            "reason": conflict["reason"] + "；后领取机升高一层，若无法保持高度则等待",
            "execution": "NOT_SENT",
        })
    return decisions


def new_batch_id():
    return f"fleet-batch-{uuid.uuid4().hex[:12]}"
