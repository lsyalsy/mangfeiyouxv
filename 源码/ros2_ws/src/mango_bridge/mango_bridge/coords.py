#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PX4 NED/FRD 与 ROS ENU/FLU 的无依赖坐标转换。

约定：
- PX4 本地位置：NED，``(north, east, down)``，单位米；
- ROS 标准位置：ENU，``(east, north, up)``，单位米；
- PX4 姿态：FRD 机体系到 NED 参考系；
- ROS 姿态：FLU 机体系到 ENU 参考系。

位置变换为 ``(x_enu, y_enu, z_enu) = (y_ned, x_ned, -z_ned)``。
姿态变换除了参考系旋转，还要把机体系从 FRD 翻成 FLU，因此不能只交换
四元数分量。四元数顺序均为 ``(w, x, y, z)``。

本模块只做向量/四元数运算，不涉及地图原点、GPS 或高程基准；航点文件中的
z 与 PX4 一样是相对本地起飞点的“向下为正”。
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence, Tuple

Vec3 = Tuple[float, float, float]
Quat = Tuple[float, float, float, float]


def ned_to_enu(x: float, y: float, z: float) -> Vec3:
    """NED 位置/速度/向量转 ENU。"""
    return (float(y), float(x), -float(z))


def enu_to_ned(x: float, y: float, z: float) -> Vec3:
    """ENU 位置/速度/向量转 NED（该变换自逆）。"""
    return (float(y), float(x), -float(z))


def frd_to_flu(x: float, y: float, z: float) -> Vec3:
    """FRD 机体系向量转 FLU 机体系。"""
    return (float(x), -float(y), -float(z))


def normalize_quaternion(q: Sequence[float]) -> Quat:
    """归一化 ``(w, x, y, z)``；零四元数抛出 ValueError。"""
    if len(q) != 4:
        raise ValueError("四元数必须包含 4 个分量 (w, x, y, z)")
    w, x, y, z = (float(v) for v in q)
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    if not math.isfinite(norm) or norm <= 1e-12:
        raise ValueError("四元数模长为零、溢出或含非有限值")
    return (w / norm, x / norm, y / norm, z / norm)


def quaternion_multiply(a: Sequence[float], b: Sequence[float]) -> Quat:
    """Hamilton 四元数乘法，输入/输出顺序均为 ``(w, x, y, z)``。"""
    aw, ax, ay, az = (float(v) for v in a)
    bw, bx, by, bz = (float(v) for v in b)
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


# NED->ENU 参考系旋转矩阵为 [[0,1,0],[1,0,0],[0,0,-1]]，
# 等价于绕 ENU 东北对角线 (1,1,0)/sqrt(2) 旋转 180 度。
# 不能误用绕 z 轴 +90 度，否则东/北方向和向下轴会出错。
_Q_NED_TO_ENU = (0.0, math.sqrt(0.5), math.sqrt(0.5), 0.0)
# FRD->FLU 机体系旋转：绕机体 x 轴 180 度；其逆等于自身。
_Q_FRD_TO_FLU = (0.0, 1.0, 0.0, 0.0)


def ned_frd_quat_to_enu_flu(q: Sequence[float]) -> Quat:
    """把 PX4 的 NED<-FRD 姿态四元数转为 ROS 的 ENU<-FLU。

    推导：``q_enu_flu = q_ned_enu * q_ned_frd * q_frd_flu``。
    输出始终归一化，避免 float32 消息累计误差影响后续使用。
    """
    q_ned_frd = normalize_quaternion(q)
    transformed = quaternion_multiply(
        quaternion_multiply(_Q_NED_TO_ENU, q_ned_frd), _Q_FRD_TO_FLU
    )
    return normalize_quaternion(transformed)


def enu_flu_quat_to_ned_frd(q: Sequence[float]) -> Quat:
    """``ned_frd_quat_to_enu_flu`` 的逆变换。"""
    q_enu_flu = normalize_quaternion(q)
    # 两个端点变换均为单位四元数，共轭即逆。
    q_enu_to_ned = (_Q_NED_TO_ENU[0], -_Q_NED_TO_ENU[1],
                    -_Q_NED_TO_ENU[2], -_Q_NED_TO_ENU[3])
    q_flu_to_frd = _Q_FRD_TO_FLU  # 绕 x 轴 180 度，逆仍为自身。
    transformed = quaternion_multiply(
        quaternion_multiply(q_enu_to_ned, q_enu_flu), q_flu_to_frd
    )
    return normalize_quaternion(transformed)


def rotate_vector(q: Sequence[float], vector: Iterable[float]) -> Vec3:
    """用 ``(w, x, y, z)`` 旋转向量，主要用于测试和辅助检查。"""
    w, x, y, z = normalize_quaternion(q)
    vx, vy, vz = (float(v) for v in vector)
    # t = 2 * (q_vec cross v)
    tx = 2.0 * (y * vz - z * vy)
    ty = 2.0 * (z * vx - x * vz)
    tz = 2.0 * (x * vy - y * vx)
    return (
        vx + w * tx + y * tz - z * ty,
        vy + w * ty + z * tx - x * tz,
        vz + w * tz + x * ty - y * tx,
    )
