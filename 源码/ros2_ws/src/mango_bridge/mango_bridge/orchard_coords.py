#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合成果园的 PX4 NED、local ENU 与 Three.js 坐标变换。

这里没有真实 UTM/WGS84 配准。Blender 与 Gazebo 均使用局部米制坐标；
网页以 home 站点为原点，X=东、Y=高度、Z=-北。
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Sequence

Number = float


def finite_vector(value: Any, length: int = 3) -> Optional[tuple[float, ...]]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        return None
    result = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        number = float(item)
        if not math.isfinite(number):
            return None
        result.append(number)
    return tuple(result)


def ned_delta_to_enu(position_ned: Sequence[Number],
                     home_ned: Sequence[Number]) -> tuple[float, float, float]:
    """返回相对 home 的 (east, north, up)，输入均为 PX4 NED 米。"""
    if len(position_ned) != 3 or len(home_ned) != 3:
        raise ValueError("position_ned/home_ned 必须各有 3 个分量")
    north = float(position_ned[0]) - float(home_ned[0])
    east = float(position_ned[1]) - float(home_ned[1])
    up = -(float(position_ned[2]) - float(home_ned[2]))
    return east, north, up


def enu_to_three(east: Number, north: Number, up: Number) -> tuple[float, float, float]:
    """local ENU -> Three.js Y-up：(x=东, y=上, z=-北)。"""
    return float(east), float(up), -float(north)


def three_yaw_from_px4(yaw_ned: Number) -> float:
    """PX4 yaw（北=0，向东为正）转为 forward=-Z 的 Three 对象 Y 旋转。"""
    return -float(yaw_ned)


def px4_ned_to_gazebo_enu(position_ned: Sequence[Number]) -> tuple[float, float, float]:
    """PX4 Gazebo 桥的直接 NED/ENU 数值交换；仅用于真值交叉检查。

    注意：EKF 本地原点可能不是 Gazebo 世界原点，不能把该结果无条件当作
    站点世界坐标。网页定位应使用 :func:`scene_pose` 的 home 相对变换。
    """
    return float(position_ned[1]), float(position_ned[0]), -float(position_ned[2])


def scene_pose(position_ned: Sequence[Number], home_ned: Sequence[Number],
               home_site: Mapping[str, Number], yaw_ned: Optional[Number] = None,
               terrain_z: Optional[Number] = None,
               world_home_z: Optional[Number] = None) -> dict:
    """生成网页/场景共用的相对位姿。

    ``home_site`` 至少包含 Blender/Gazebo 世界坐标 x/y/z。返回的 scene_x/y/z
    是相对 home 站点的 Three 坐标；blender_x/y/z 是局部世界坐标估计。
    """
    east, north, up = ned_delta_to_enu(position_ned, home_ned)
    sx, sy, sz = enu_to_three(east, north, up)
    ground = float(home_site["z"] if terrain_z is None else terrain_z)
    # PX4 home 的 Z 可能是托盘支撑面，而网页原点仍是旧地面。显式给出
    # world_home_z 时，把相对 up 加回该世界高度，避免实时模型穿透托盘。
    world_z = float(home_site["z"] if world_home_z is None else world_home_z) + up
    result = {
        "frame": "relative_home_enu_three_yup",
        "east_m": east,
        "north_m": north,
        "up_m": up,
        "scene_x": sx,
        "scene_y": world_z - float(home_site["z"]),
        "scene_z": sz,
        "blender_x": float(home_site["x"]) + east,
        "blender_y": float(home_site["y"]) + north,
        "blender_z": world_z,
        "home_terrain_z": ground,
        "height_above_home_m": up,
    }
    if yaw_ned is not None and math.isfinite(float(yaw_ned)):
        result["yaw_ned_rad"] = float(yaw_ned)
        result["scene_y_rad"] = three_yaw_from_px4(yaw_ned)
    return result


def normalize_sequence(value: Any) -> int:
    """状态序号只接受非负整数；缺失/非法值返回 -1。"""
    if isinstance(value, bool):
        return -1
    try:
        number = int(value)
    except (TypeError, ValueError):
        return -1
    return number if number >= 0 else -1


def is_stale(status: Mapping[str, Any], now: Number, max_age_s: Number = 3.0) -> bool:
    """优先使用网关 monotic 年龄；否则使用 server_time 与本机时钟。"""
    age = status.get("status_age_s")
    if isinstance(age, (int, float)) and not isinstance(age, bool) and math.isfinite(age):
        return float(age) > float(max_age_s)
    server_time = status.get("server_time")
    if isinstance(server_time, (int, float)) and math.isfinite(server_time):
        return float(now) - float(server_time) > float(max_age_s)
    return True
