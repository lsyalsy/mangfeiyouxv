"""果园 SITL 的纯安全判据，不依赖 rclpy/PX4 消息，便于离线回归。"""
from __future__ import annotations

import math
from typing import Iterable, Optional, Sequence, Tuple

Vec3 = Tuple[float, float, float]


def home_stability(
    samples: Sequence[Tuple[float, Vec3, int]],
    velocity: Iterable[float],
    now: float,
    *,
    window_s: float = 10.0,
    min_samples: int = 50,
    min_span_s: float = 9.0,
    max_axis_peak_to_peak_m: float = 0.25,
    max_speed_mps: float = 0.35,
):
    """返回 (stable, median_home_ned, reason)。home 只能由静止窗口产生。"""
    recent = [row for row in samples if now - row[0] <= window_s]
    if len(recent) < min_samples or recent[-1][0] - recent[0][0] < min_span_s:
        return False, None, "有效定位样本不足 9 s / 50 帧"
    if len({row[2] for row in recent}) != 1:
        return False, None, "定位 reset_counter 在采样窗口内变化"
    for axis, name in enumerate(("N", "E", "D")):
        values = [row[1][axis] for row in recent]
        peak_to_peak = max(values) - min(values)
        if peak_to_peak > max_axis_peak_to_peak_m:
            return False, None, f"静止 10 s 内{name}位置峰峰值 {peak_to_peak:.2f}m >0.25m"
    speed = tuple(velocity)
    if len(speed) == 3 and all(math.isfinite(v) for v in speed):
        horizontal = math.hypot(speed[0], speed[1])
        if horizontal > max_speed_mps or abs(speed[2]) > max_speed_mps:
            return False, None, "静止速度仍 >0.35m/s"
    home = tuple(
        sorted(row[1][axis] for row in recent)[len(recent) // 2]
        for axis in range(3)
    )
    return True, home, ""


def position_jump_fault(
    previous: Optional[Vec3],
    current: Vec3,
    elapsed_s: float,
    *,
    max_jump_m: float = 8.0,
    implausible_speed_mps: float = 15.0,
    speed_check_min_dt_s: float = 0.08,
) -> str:
    """检测飞行中相邻有效 odom 的瞬移/异常速度；返回空字符串表示通过。"""
    if previous is None:
        return ""
    elapsed = max(1e-3, min(1.0, elapsed_s))
    jump = math.sqrt(sum((a - b) ** 2 for a, b in zip(current, previous)))
    speed = jump / elapsed
    if jump > max_jump_m or (
        elapsed >= speed_check_min_dt_s and speed > implausible_speed_mps
    ):
        return (
            f"定位相邻帧异常跳跃 jump={jump:.2f}m "
            f"dt={elapsed:.3f}s speed={speed:.1f}m/s"
        )
    return ""
