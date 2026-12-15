#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""性能基线采集器（阶段一交付物）

在仿真运行期间订阅 /clock，按秒采集 RTF、CPU、内存、GPU，输出 CSV 与汇总 JSON。
不依赖 Gazebo 内部话题，只要仿真发布了 /clock 就能用（PX4 SITL + Gazebo 默认发布）。

用法：
    # 终端 A：启动仿真（示例，按你的 launch 替换）
    # 终端 B：
    python3 bench_recorder.py --tier S0 --duration 300 --out results/S0

判定与退出码：
    PASS    0：采集完整、/clock 与有效 RTF 样本充足，且 rtf_mean >= target
    FAIL    1：采集完整且 RTF 实测有效，但 rtf_mean < target
    INVALID 2：无 /clock、无有效样本、提前终止或仿真中断；不得当作性能 FAIL/PASS
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import rclpy
from rclpy.node import Node
from rosgraph_msgs.msg import Clock

try:
    import psutil
except ImportError:
    print("缺少 psutil：python3 -m pip install psutil")
    sys.exit(2)


EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_INVALID = 2
STATUS_EXIT_CODES = {
    "PASS": EXIT_PASS,
    "FAIL": EXIT_FAIL,
    "INVALID": EXIT_INVALID,
}
DEFAULT_MIN_SAMPLES = 1


def gpu_stats() -> tuple:
    """WSL2 下 nvidia-smi 可用；不可用时返回 (None, None)。"""
    try:
        output = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used",
             "--format=csv,noheader,nounits"],
            timeout=2, text=True, stderr=subprocess.DEVNULL)
        first = output.strip().splitlines()[0]
        util, memory = (part.strip() for part in first.split(","))
        return float(util), float(memory)
    except (OSError, subprocess.SubprocessError, IndexError, ValueError, AttributeError):
        return None, None


class Recorder(Node):
    def __init__(self) -> None:
        super().__init__("bench_recorder")
        self.latest_sim = None
        self.last_clock_wall = None
        self.sim_at_sample = None
        self.wall_at_sample = None
        self.clock_regressed = False
        self.create_subscription(Clock, "/clock", self._on_clock, 100)

    def _on_clock(self, msg: Clock) -> None:
        sim = msg.clock.sec + msg.clock.nanosec * 1e-9
        if self.latest_sim is not None and sim + 1e-6 < self.latest_sim:
            # /clock 回退通常意味着仿真器重启或重建，不能与前一段拼成同一轮 RTF。
            self.clock_regressed = True
        self.latest_sim = sim
        self.last_clock_wall = time.monotonic()

    def sample(self, use_gpu: bool) -> dict:
        now = time.monotonic()
        sim = self.latest_sim
        if sim is not None and self.sim_at_sample is not None:
            sim_delta = sim - self.sim_at_sample
            wall_delta = now - self.wall_at_sample
            rtf = sim_delta / wall_delta if wall_delta > 0 else None
        else:
            rtf = None
        self.sim_at_sample = sim
        self.wall_at_sample = now

        gpu_util, gpu_mem = gpu_stats() if use_gpu else (None, None)
        return {
            "sim_time_s": round(sim, 3) if sim is not None else "",
            "rtf": round(rtf, 4) if rtf is not None else "",
            "cpu_pct": round(psutil.cpu_percent(interval=None), 2),
            "mem_used_mb": round(psutil.virtual_memory().used / 1024 / 1024, 1),
            "gpu_util_pct": gpu_util if gpu_util is not None else "",
            "gpu_mem_mb": gpu_mem if gpu_mem is not None else "",
        }


def percentile(values: list, q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[index]


def _finite_float(value) -> float | None:
    """把采样值转为有限浮点数；空字符串、布尔值和 NaN/Inf 均视为缺失。"""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def classify_status(*, clock_seen: bool, sample_count: int, mean_rtf: float | None,
                    target: float, completed: bool = True,
                    interrupted: bool = False, simulation_interrupted: bool = False,
                    min_samples: int = DEFAULT_MIN_SAMPLES,
                    abort_reason: str = "") -> tuple[bool, str, list[str]]:
    """纯函数判定采集有效性与性能状态，便于离线回归测试。

    valid=true 表示“有可用于性能比较的实测结果”，因此实测 FAIL 也为 true；
    PASS/FAIL 是性能结论，INVALID 是证据链或采集完整性不成立。
    """
    required = max(1, int(min_samples))
    reasons = []
    if not clock_seen:
        reasons.append("未收到 /clock：检查仿真是否启动、use_sim_time 是否生效")
    if interrupted or abort_reason:
        reasons.append("采集提前终止或异常退出" + (f"：{abort_reason}" if abort_reason else ""))
    elif not completed:
        reasons.append("采集未达到完整时长（提前终止）")
    if simulation_interrupted:
        reasons.append("检测到 /clock 长时间中断、回退或仿真器退出")
    if sample_count < required:
        reasons.append(f"预热后有效 RTF 样本不足：{sample_count}/{required}")

    if reasons:
        return False, "INVALID", reasons
    if mean_rtf is None:
        # 防御性兜底：样本计数与均值必须同时有效。
        return False, "INVALID", ["RTF 均值不可用"]
    if mean_rtf < target:
        return True, "FAIL", [f"实测 RTF 均值 {mean_rtf:.4f} 低于阈值 {target:g}"]
    return True, "PASS", []


def summarize(rows: list, warmup: float, tier: str, target: float,
              duration: float, clock_seen: bool, completed: bool = True,
              interrupted: bool = False, simulation_interrupted: bool = False,
              elapsed_s: float | None = None,
              min_samples: int = DEFAULT_MIN_SAMPLES,
              abort_reason: str = "",
              early_terminated: bool | None = None) -> dict:
    measured = []
    for row in rows:
        elapsed = _finite_float(row.get("elapsed_s"))
        rtf = _finite_float(row.get("rtf"))
        if (elapsed is None or elapsed < warmup or rtf is None or rtf < 0):
            continue
        measured.append((row, rtf))

    rtfs = [rtf for _, rtf in measured]
    cpus = [value for row, _ in measured
            if (value := _finite_float(row.get("cpu_pct"))) is not None]
    mems = [value for row, _ in measured
            if (value := _finite_float(row.get("mem_used_mb"))) is not None]
    gpus = [value for row, _ in measured
            if (value := _finite_float(row.get("gpu_util_pct"))) is not None]
    gpu_mems = [value for row, _ in measured
                if (value := _finite_float(row.get("gpu_mem_mb"))) is not None]

    if early_terminated is not None:
        interrupted = interrupted or bool(early_terminated)
    if elapsed_s is not None:
        actual_elapsed = _finite_float(elapsed_s)
        if actual_elapsed is None or actual_elapsed + 1e-6 < float(duration):
            completed = False

    observed_mean = sum(rtfs) / len(rtfs) if rtfs else None
    valid, status, reasons = classify_status(
        clock_seen=bool(clock_seen),
        sample_count=len(rtfs),
        mean_rtf=observed_mean,
        target=target,
        completed=completed,
        interrupted=interrupted,
        simulation_interrupted=simulation_interrupted,
        min_samples=min_samples,
        abort_reason=abort_reason,
    )

    # INVALID 的原始行仍保留在 CSV，但正式 RTF 统计置空，避免把缺时钟/中途崩溃
    # 的局部样本或 rtf=0 当成可比较的性能结果。
    if valid and observed_mean is not None:
        rtf_mean = round(observed_mean, 4)
        rtf_p10 = round(percentile(rtfs, 0.10), 4)
        rtf_min = round(min(rtfs), 4)
    else:
        rtf_mean = None
        rtf_p10 = None
        rtf_min = None

    early_terminated = bool(interrupted or abort_reason or not completed)
    return {
        "tier": tier,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "duration_s": duration,
        "elapsed_s": round(elapsed_s, 2) if _finite_float(elapsed_s) is not None else None,
        "warmup_s": warmup,
        "samples": len(rows),
        "measured_samples": len(measured),
        "min_samples": max(1, int(min_samples)),
        "clock_seen": bool(clock_seen),
        "completed": bool(completed),
        "early_terminated": early_terminated,
        "simulation_interrupted": bool(simulation_interrupted),
        "target_rtf": target,
        "valid": valid,
        "status": status,
        "exit_code": STATUS_EXIT_CODES[status],
        "rtf_mean": rtf_mean,
        "rtf_p10": rtf_p10,
        "rtf_min": rtf_min,
        "cpu_mean_pct": round(sum(cpus) / len(cpus), 2) if cpus else 0.0,
        "cpu_max_pct": round(max(cpus), 2) if cpus else 0.0,
        "mem_peak_mb": round(max(mems), 1) if mems else 0.0,
        "gpu_util_mean_pct": round(sum(gpus) / len(gpus), 2) if gpus else None,
        "gpu_mem_peak_mb": round(max(gpu_mems), 1) if gpu_mems else None,
        # 旧字段保留：仅完整有效且达到阈值时为 true。
        "passed": status == "PASS",
        "notes": "；".join(reasons),
    }


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="采集性能基线（RTF/CPU/内存/GPU）")
    parser.add_argument("--tier", required=True, help="场景编号，如 S0")
    parser.add_argument("--duration", type=float, default=300.0, help="采集时长（墙钟秒）")
    parser.add_argument("--warmup", type=float, default=20.0, help="预热时长（不计入统计）")
    parser.add_argument("--interval", type=float, default=1.0, help="采样间隔（秒）")
    parser.add_argument("--target-rtf", type=float, default=0.9, help="RTF 判定阈值")
    parser.add_argument("--out", type=Path, default=None, help="输出前缀，默认 results/<tier>_<时间>")
    parser.add_argument("--no-gpu", action="store_true", help="不查询 nvidia-smi")
    parser.add_argument("--clock-timeout", type=float, default=10.0,
                        help="/clock 中断超过该秒数即标记仿真中断；从未收到时仅告警")
    parser.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES,
                        help="预热后判定有效所需的最少 RTF 样本数（默认 1）")
    args = parser.parse_args(argv)
    if args.duration <= args.warmup:
        parser.error("--duration 必须大于 --warmup")
    if args.interval < 0.1:
        parser.error("--interval 不能小于 0.1 秒")
    if args.clock_timeout <= 0:
        parser.error("--clock-timeout 必须大于 0")
    if args.min_samples < 1:
        parser.error("--min-samples 不能小于 1")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    prefix = args.out or Path("results") / (
        f"{args.tier}_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    prefix.parent.mkdir(parents=True, exist_ok=True)
    csv_path = prefix.parent / (prefix.name + ".csv")
    summary_path = prefix.parent / (prefix.name + "_summary.json")

    node = None
    rows = []
    clock_seen = False
    interrupted = False
    simulation_interrupted = False
    abort_reason = ""
    start = time.monotonic()
    next_sample = start
    next_log = start + 10
    clock_warned = False
    elapsed = 0.0

    try:
        rclpy.init()
        node = Recorder()
        psutil.cpu_percent(interval=None)
        while True:
            elapsed = time.monotonic() - start
            if elapsed >= args.duration:
                break
            if not rclpy.ok():
                interrupted = True
                abort_reason = "rclpy 上下文已关闭"
                break

            rclpy.spin_once(node, timeout_sec=0.05)
            now = time.monotonic()
            if node.last_clock_wall is not None:
                clock_seen = True
                clock_age = now - node.last_clock_wall
                if clock_age > args.clock_timeout or node.clock_regressed:
                    simulation_interrupted = True
                    abort_reason = ("/clock 回退或仿真器重启" if node.clock_regressed
                                    else f"/clock 已中断 {clock_age:.1f}s")
                    print(f"[ERROR] {abort_reason}，停止本轮采集")
                    break
            elif now - start > args.clock_timeout and not clock_warned:
                print("[WARN] 尚未收到 /clock；本轮即使采满时长也会标记 INVALID")
                clock_warned = True

            if now >= next_sample:
                row = node.sample(not args.no_gpu)
                row["elapsed_s"] = round(now - start, 2)
                rows.append(row)
                if node.last_clock_wall is not None:
                    clock_seen = True
                next_sample = now + args.interval
            if now >= next_log:
                rtf = next((r["rtf"] for r in reversed(rows)
                            if _finite_float(r.get("rtf")) is not None), "")
                print(f"[{args.tier}] {elapsed:5.0f}s  RTF={rtf}  样本={len(rows)}")
                next_log = now + 10
    except KeyboardInterrupt:
        interrupted = True
        print("\n提前结束采集")
    except Exception as exc:  # 保留原始 CSV/JSON，让异常轮次以 INVALID 退出。
        interrupted = True
        abort_reason = f"{type(exc).__name__}: {exc}"
        print(f"\n[ERROR] 采集异常：{abort_reason}")
    finally:
        elapsed = time.monotonic() - start
        if node is not None and node.last_clock_wall is not None:
            final_clock_age = time.monotonic() - node.last_clock_wall
            if clock_seen and final_clock_age > args.clock_timeout:
                simulation_interrupted = True
                if not abort_reason:
                    abort_reason = f"结束时 /clock 已中断 {final_clock_age:.1f}s"
        try:
            if node is not None:
                node.destroy_node()
        except Exception as exc:
            if not abort_reason:
                abort_reason = f"节点关闭异常：{type(exc).__name__}: {exc}"
            interrupted = True
        try:
            if rclpy.ok():
                rclpy.shutdown()
        except Exception as exc:
            if not abort_reason:
                abort_reason = f"rclpy 关闭异常：{type(exc).__name__}: {exc}"
            interrupted = True

    if not clock_seen:
        print("[WARN] 全程未收到 /clock，RTF 无法计算：先启动仿真，再启动本采集器")

    completed = (elapsed + 1e-6 >= args.duration
                 and not interrupted and not simulation_interrupted)
    summary = summarize(rows, args.warmup, args.tier, args.target_rtf,
                        args.duration, clock_seen, completed=completed,
                        interrupted=interrupted,
                        simulation_interrupted=simulation_interrupted,
                        elapsed_s=elapsed, min_samples=args.min_samples,
                        abort_reason=abort_reason)

    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "elapsed_s", "sim_time_s", "rtf", "cpu_pct",
            "mem_used_mb", "gpu_util_pct", "gpu_mem_mb"])
        writer.writeheader()
        writer.writerows(rows)
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8", newline="\n")

    print(f"\nCSV  ：{csv_path}")
    print(f"汇总 ：{summary_path}")
    if summary["rtf_mean"] is None:
        print("RTF  ：无有效均值（局部/原始样本仅保留在 CSV，不参与性能判定）")
    else:
        print(f"RTF  ：均值 {summary['rtf_mean']}，P10 {summary['rtf_p10']}，"
              f"最小 {summary['rtf_min']}（阈值 {args.target_rtf}）")
    print(f"结论：{args.tier} {summary['status']}（退出码 {summary['exit_code']}）")
    if summary["notes"]:
        print(f"原因：{summary['notes']}")
    return int(summary["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
