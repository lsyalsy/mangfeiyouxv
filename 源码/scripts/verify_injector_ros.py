#!/usr/bin/env python3
"""在 ROS 2 Jazzy 中实测 mango_injector 的 time/pose 收发与去重。

仅使用临时合成事件，不读取或改写 events/out 归档，也不依赖 PX4/Gazebo。
运行前 source /opt/ros/jazzy/setup.bash 和 mango_ros_ws/install/setup.bash。
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import rclpy
from geometry_msgs.msg import PoseStamped
from rclpy.node import Node
from std_msgs.msg import String


def event(event_id: str, x: float, y: float, radius: float = 4.0) -> dict:
    return {
        "event_id": event_id,
        "tree_id": f"T-{event_id}",
        "category": "PEST",
        "severity": 2,
        "x": x,
        "y": y,
        "z": 0.0,
        "trigger_radius_m": radius,
        "action": "RECHECK",
        "disposal": "v1_recheck",
        "status": "PENDING",
    }


class Observer(Node):
    def __init__(self, event_topic: str, pose_topic: str) -> None:
        super().__init__("mango_injector_runtime_verifier")
        self.events = []
        self.pose_pub = self.create_publisher(PoseStamped, pose_topic, 10)
        self.create_subscription(String, event_topic, self._on_event, 20)

    def _on_event(self, msg: String) -> None:
        self.events.append(json.loads(msg.data))

    def spin_for(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            rclpy.spin_once(self, timeout_sec=0.05)

    def publish_pose(self, x: float, y: float) -> None:
        msg = PoseStamped()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = "map"
        msg.pose.position.x = x
        msg.pose.position.y = y
        msg.pose.position.z = 5.0
        msg.pose.orientation.w = 1.0
        self.pose_pub.publish(msg)


def write_library(path: Path, events: list[dict]) -> None:
    path.write_text(
        json.dumps({"schema_version": "test-synthetic-v1", "events": events},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def run_injector(*, library: Path, mode: str, event_topic: str,
                 pose_topic: str, log_path: Path, stdout_path: Path,
                 interval: float = 0.35) -> subprocess.Popen:
    cmd = [
        sys.executable, "-m", "mango_injector.injector_node", "--ros-args",
        "-p", f"library:={library}",
        "-p", f"mode:={mode}",
        "-p", f"topic:={event_topic}",
        "-p", f"pose_topic:={pose_topic}",
        "-p", f"log_path:={log_path}",
        "-p", f"interval_s:={interval}",
    ]
    handle = stdout_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd, stdout=handle, stderr=subprocess.STDOUT,
        start_new_session=True, env=os.environ.copy(),
    )
    proc._mango_log_handle = handle  # type: ignore[attr-defined]
    return proc


def stop_injector(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    proc._mango_log_handle.close()  # type: ignore[attr-defined]


def unique_ids(events: list[dict]) -> list[str]:
    return [str(item.get("event_id")) for item in events]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    rclpy.init()
    observer = Observer("/mango_test/event", "/mango_test/uav_pose")
    report = {
        "evidence": "REAL_ROS2_TOPICS_SYNTHETIC_EVENTS; NOT_ORCHARD_FIELD_DATA",
        "time": {}, "pose": {},
    }
    rc = 0
    with tempfile.TemporaryDirectory(prefix="mango_injector_ros_") as tmp:
        tmp_path = Path(tmp)

        time_lib = tmp_path / "time_events.json"
        write_library(time_lib, [event("TIME-1", 0, 0), event("TIME-2", 0, 0)])
        time_proc = run_injector(
            library=time_lib, mode="time",
            event_topic="/mango_test/event",
            pose_topic="/mango_test/uav_pose",
            log_path=out / "time_triggered.jsonl",
            stdout_path=out / "time_injector.log",
        )
        try:
            for _ in range(100):
                observer.spin_for(0.1)
                if len(observer.events) >= 2:
                    break
            ids = unique_ids(observer.events)
            report["time"] = {
                "received_ids": ids,
                "pass": ids == ["TIME-1", "TIME-2"],
            }
            if not report["time"]["pass"]:
                rc = 1
        finally:
            stop_injector(time_proc)

        observer.events.clear()
        pose_lib = tmp_path / "pose_events.json"
        write_library(pose_lib, [
            event("POSE-NEAR", 10.0, 20.0, 4.0),
            event("POSE-FAR", 100.0, 100.0, 4.0),
        ])
        pose_proc = run_injector(
            library=pose_lib, mode="pose",
            event_topic="/mango_test/event",
            pose_topic="/mango_test/uav_pose",
            log_path=out / "pose_triggered.jsonl",
            stdout_path=out / "pose_injector.log",
        )
        try:
            # 先让订阅建立；同一位置连续发布，验证重复位姿不会重复触发。
            observer.spin_for(1.0)
            end = time.monotonic() + 8.0
            while time.monotonic() < end:
                observer.publish_pose(10.0, 20.0)
                observer.spin_for(0.1)
                if "POSE-NEAR" in unique_ids(observer.events):
                    break
            near_count = unique_ids(observer.events).count("POSE-NEAR")
            for _ in range(30):
                observer.publish_pose(10.0, 20.0)
                observer.spin_for(0.1)
            near_after_repeat = unique_ids(observer.events).count("POSE-NEAR")

            end = time.monotonic() + 8.0
            while time.monotonic() < end:
                observer.publish_pose(100.0, 100.0)
                observer.spin_for(0.1)
                if "POSE-FAR" in unique_ids(observer.events):
                    break
            ids = unique_ids(observer.events)
            report["pose"] = {
                "received_ids": ids,
                "near_count_after_first": near_count,
                "near_count_after_repeated_pose": near_after_repeat,
                "pass": (
                    ids.count("POSE-NEAR") == 1
                    and ids.count("POSE-FAR") == 1
                    and "POSE-FAR" not in ids[:ids.index("POSE-NEAR")]
                ),
            }
            if not report["pose"]["pass"]:
                rc = 1
        finally:
            stop_injector(pose_proc)

    observer.destroy_node()
    if rclpy.ok():
        rclpy.shutdown()
    report["overall"] = "PASS" if rc == 0 else "FAIL"
    (out / "injector_ros_summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
