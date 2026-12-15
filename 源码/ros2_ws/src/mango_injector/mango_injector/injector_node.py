#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事件注入器：把事件库中的事件发布到 /inspection/event。

三种模式：
    time   —— 按固定间隔顺序发布（阶段一没有无人机时也能跑通链路）
    pose   —— 订阅无人机位姿，事件进入 trigger_radius_m 后触发
    manual —— 终端交互，答辩演示可现场点火/触发指定事件

话题消息暂用 std_msgs/String 承载事件 JSON（字段与事件库一致），
阶段四接入自定义消息时可替换 publisher 类型，事件库无需改动。
"""

from __future__ import annotations

import json
import threading
import time
import types
from pathlib import Path

import rclpy
from geometry_msgs.msg import PoseStamped
from rclpy.node import Node
from std_msgs.msg import String

from .trigger_logic import collect_distance_triggers

REQUIRED_KEYS = ("event_id", "x", "y", "trigger_radius_m", "category")


class InjectorNode(Node):
    def __init__(self) -> None:
        super().__init__("mango_injector")

        self.declare_parameter("library", "")
        self.declare_parameter("topic", "/inspection/event")
        self.declare_parameter("mode", "time")
        self.declare_parameter("interval_s", 3.0)
        self.declare_parameter("pose_topic", "/inspection/uav_pose")
        self.declare_parameter("log_path", "triggered_events.jsonl")
        self.declare_parameter("loop", False)

        library = self.get_parameter("library").get_parameter_value().string_value
        self.topic = self.get_parameter("topic").get_parameter_value().string_value
        self.mode = self.get_parameter("mode").get_parameter_value().string_value
        self.interval_s = self.get_parameter("interval_s").get_parameter_value().double_value
        self.pose_topic = self.get_parameter("pose_topic").get_parameter_value().string_value
        self.loop = self.get_parameter("loop").get_parameter_value().bool_value
        log_path = self.get_parameter("log_path").get_parameter_value().string_value

        if self.mode not in ("time", "pose", "manual"):
            raise RuntimeError(f"mode 必须是 time/pose/manual，实际 {self.mode}")

        self.events = self._load_library(library)
        self.pending = list(self.events)
        self.queue = list(self.events)
        self.index = 0
        self.triggered_ids = set()
        self.pose = None
        self.running = True
        self.lock = threading.Lock()

        self.log_file = Path(log_path)
        if self.log_file.parent and not self.log_file.parent.exists():
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.log_handle = self.log_file.open("a", encoding="utf-8")

        self.publisher = self.create_publisher(String, self.topic, 10)
        self.get_logger().info(
            f"事件库 {Path(library).name}：{len(self.events)} 条；"
            f"模式 {self.mode}；话题 {self.topic}")

        if self.mode == "time":
            self.create_timer(max(0.2, self.interval_s), self._publish_next)
        elif self.mode == "pose":
            self.create_subscription(PoseStamped, self.pose_topic, self._on_pose, 10)
            self.get_logger().info(f"等待位姿话题 {self.pose_topic}")
        else:
            threading.Thread(target=self._console_loop, daemon=True).start()

    def _load_library(self, path: str) -> list:
        if not path:
            raise RuntimeError("未设置 library 参数：--ros-args -p library:=<事件库.json>")
        file_path = Path(path)
        if not file_path.is_file():
            raise RuntimeError(f"事件库不存在：{file_path}")
        data = json.loads(file_path.read_text(encoding="utf-8"))
        events = data.get("events")
        if not isinstance(events, list) or not events:
            raise RuntimeError("事件库 events 为空")
        for i, event in enumerate(events):
            missing = [key for key in REQUIRED_KEYS if key not in event]
            if missing:
                raise RuntimeError(f"第 {i} 条事件缺少字段：{missing}")
        return events

    def _on_pose(self, msg: PoseStamped) -> None:
        self.pose = msg.pose.position
        hit = self._collect_within_radius(self.pose.x, self.pose.y)
        for event in hit:
            self._publish(event)

    def _collect_within_radius(self, x: float, y: float) -> list:
        with self.lock:
            hit, remaining, newly_triggered = collect_distance_triggers(
                self.pending, x, y, self.triggered_ids
            )
            self.pending = remaining
            # 在发布前先占位，避免并发位姿回调重复选中同一 event_id。
            self.triggered_ids.update(newly_triggered)
        return hit

    def _publish_next(self) -> None:
        with self.lock:
            while (self.index < len(self.queue)
                   and self.queue[self.index]["event_id"] in self.triggered_ids):
                self.index += 1
            if self.index >= len(self.queue):
                if self.loop and self.queue:
                    self.index = 0
                    while (self.index < len(self.queue)
                           and self.queue[self.index]["event_id"] in self.triggered_ids):
                        self.index += 1
                if self.index >= len(self.queue):
                    return
            event = self.queue[self.index]
            self.index += 1
            if event in self.pending:
                self.pending.remove(event)
        self._publish(event)

    def _publish(self, event: dict) -> None:
        if event.get("status") != "TRIGGERED":
            event = dict(event)
            event["status"] = "TRIGGERED"
        message = String()
        message.data = json.dumps(event, ensure_ascii=False)
        self.publisher.publish(message)

        with self.lock:
            self.triggered_ids.add(event.get("event_id"))

        record = {
            "event_id": event.get("event_id"),
            "category": event.get("category"),
            "tree_id": event.get("tree_id"),
            "disposal": event.get("disposal"),
            "action": event.get("action"),
            "triggered_wall_s": round(time.time(), 3),
            "mode": self.mode,
        }
        self.log_handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.log_handle.flush()

        remaining = len(self.events) - len(self.triggered_ids)
        self.get_logger().info(
            f"[EVENT] {event.get('event_id')} {event.get('category')} "
            f"sev={event.get('severity')} -> {event.get('action')}（剩余 {remaining}）")

    def _console_loop(self) -> None:
        self._print_help()
        while self.running and rclpy.ok():
            try:
                line = input("injector> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not line:
                continue
            parts = line.split()
            command = parts[0].lower()

            if command in ("quit", "exit", "q"):
                self.running = False
                break
            if command == "help":
                self._print_help()
            elif command == "list":
                limit = int(parts[1]) if len(parts) > 1 else 20
                for event in self.pending[:limit]:
                    print(f"  {event['event_id']}  {event.get('category'):8s} "
                          f"sev={event.get('severity')}  tree={event.get('tree_id')}")
                print(f"  ... 共 {len(self.pending)} 条待触发")
            elif command == "next":
                self._publish_next()
            elif command == "trigger" and len(parts) > 1:
                target = next((e for e in self.pending if e["event_id"] == parts[1]), None)
                if target is None:
                    print(f"  未找到待触发事件 {parts[1]}")
                else:
                    with self.lock:
                        self.pending.remove(target)
                    self._publish(target)
            elif command == "pos" and len(parts) >= 3:
                x, y = float(parts[1]), float(parts[2])
                self.pose = types.SimpleNamespace(x=x, y=y, z=0.0)
                hit = self._collect_within_radius(x, y)
                for event in hit:
                    self._publish(event)
                print(f"  虚拟位姿 ({x:.1f}, {y:.1f})，触发 {len(hit)} 条")
            elif command == "status":
                print(f"  事件总数 {len(self.events)}，待触发 {len(self.pending)}，"
                      f"已触发 {len(self.triggered_ids)}")
            else:
                print("  未知命令，输入 help 查看")

    @staticmethod
    def _print_help() -> None:
        print("命令：list [n] | next | trigger <event_id> | pos <x> <y> | status | quit")

    def shutdown(self) -> None:
        if not self.running and self.log_handle.closed:
            return
        self.running = False
        triggered = len(self.triggered_ids)
        self.get_logger().info(f"注入结束：触发 {triggered}/{len(self.events)} 条，"
                               f"日志 {self.log_file}")
        if not self.log_handle.closed:
            self.log_handle.close()


def main(args=None) -> int:
    rclpy.init(args=args)
    try:
        node = InjectorNode()
    except Exception as exc:  # 参数或事件库错误时给出可读提示
        print(f"[injector] 启动失败：{exc}")
        rclpy.shutdown()
        return 1

    try:
        while rclpy.ok() and node.running:
            rclpy.spin_once(node, timeout_sec=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        node.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
